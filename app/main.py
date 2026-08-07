from __future__ import annotations

import asyncio
import logging
import subprocess
from contextlib import asynccontextmanager
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from dataclasses import asdict

import cv2
import httpx
import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware
from websockets.asyncio.client import connect as websocket_connect

from .config import settings
from .database import EventDatabase, CameraRecord, NvrRecord
from .lpr import LprEngine
from .plates import normalize_plate
from .worker import EventProcessor, RecognitionWorker, LATEST_TRACKING_DATA
from .vehicle import UltralyticsVehicleDetector
from .inference_server import RemoteLprEngine, RemoteVehicleDetector
from .schemas import (
    CameraCreate,
    CameraUpdate,
    camera_to_public,
    NvrChannelProbe,
    NvrCreate,
    NvrImportRequest,
    NvrPublic,
    NvrUpdate,
)
from .nvr_discovery import (
    discover_channels,
    probe_channels_rtsp,
    probe_nvr_cameras,
)
from .playback import nvr_live_source, register_go2rtc_stream, remove_go2rtc_stream


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
LOGGER = logging.getLogger(__name__)

settings.data_dir.mkdir(parents=True, exist_ok=True)
settings.event_dir.mkdir(parents=True, exist_ok=True)
(settings.data_dir / "videos").mkdir(parents=True, exist_ok=True)
cv2.setNumThreads(settings.ai_cpu_threads)
database = EventDatabase(settings.database_path)

LPR_KWARGS = {
    "detector_threshold": settings.ai_min_detection_confidence,
    "cpu_threads": settings.ai_cpu_threads,
    "device": settings.ai_device,
}

VEHICLE_DETECTOR_KWARGS = {
    "model_path": settings.vehicle_model_path,
    "confidence_threshold": settings.vehicle_detection_confidence,
    "nms_threshold": settings.vehicle_nms_iou,
    "cpu_threads": settings.ai_cpu_threads,
    "device": settings.ai_device,
    "image_size": settings.vehicle_detection_image_size,
    "max_detections": settings.vehicle_max_detections,
    "half_precision": settings.vehicle_half_precision,
    "max_batch_size": settings.vehicle_batch_size,
    "batch_wait_ms": settings.vehicle_batch_wait_ms,
}


def build_ai_backends():
    """Dựng bộ nhận diện xe và bộ đọc biển số.

    Ưu tiên đưa CẢ HAI sang một tiến trình con (chung GPU context); hỏng thì
    lùi về chạy trong tiến trình chính như trước.
    """
    if settings.vehicle_separate_process:
        try:
            remote = RemoteVehicleDetector(
                dict(VEHICLE_DETECTOR_KWARGS),
                lpr_kwargs=dict(LPR_KWARGS),
                vehicle_processes=settings.vehicle_inference_processes,
                plate_processes=settings.plate_inference_processes,
                handler_threads=settings.vehicle_inference_threads,
            )
            LOGGER.info("Nhận diện xe + đọc biển số chạy ở tiến trình riêng")
            return (
                remote if settings.vehicle_detection_enabled else None,
                RemoteLprEngine(remote, LprEngine.__name__),
            )
        except Exception:
            LOGGER.exception(
                "Không tách được tiến trình nhận diện; chạy trong tiến trình chính"
            )
    local_lpr = LprEngine(**LPR_KWARGS)
    local_detector = (
        UltralyticsVehicleDetector(**VEHICLE_DETECTOR_KWARGS)
        if settings.vehicle_detection_enabled
        else None
    )
    return local_detector, local_lpr


vehicle_detector, engine = build_ai_backends()
processor = EventProcessor(settings, database, engine)
workers: dict[str, RecognitionWorker] = {}
ffmpeg_processes: dict[str, subprocess.Popen] = {}
STATIC_DIR = Path(__file__).parent / "static"


async def register_camera_to_go2rtc(camera_id: str, rtsp_url: str) -> None:
    if rtsp_url.startswith("file://"):
        return

    timeout = httpx.Timeout(5.0, connect=3.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        try:
            response = await client.put(
                f"{settings.go2rtc_url}/api/streams",
                params={"src": rtsp_url, "name": camera_id},
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            LOGGER.warning(
                "Failed to register camera %s to go2rtc (%s)",
                camera_id,
                type(exc).__name__,
            )


async def initialize_camera_worker(
    camera: CameraRecord,
) -> RecognitionWorker | None:
    try:
        await register_camera_to_go2rtc(camera.id, camera.rtsp_url)
        worker = await asyncio.to_thread(
            RecognitionWorker,
            settings=settings,
            processor=processor,
            camera=camera,
            vehicle_detector=vehicle_detector,
        )
        workers[camera.id] = worker
        await asyncio.to_thread(worker.start)
        return worker
    except asyncio.CancelledError:
        raise
    except Exception:
        LOGGER.exception("Failed to start camera worker %s", camera.id)
        return None


async def initialize_camera_workers(cameras: list[CameraRecord]) -> None:
    await asyncio.gather(
        *(initialize_camera_worker(camera) for camera in cameras),
    )


async def health_monitor_loop():
    last_status: dict[str, str] = {}
    while True:
        for cam_id, worker in list(workers.items()):
            try:
                stat = worker.status()
                now = datetime.now(timezone.utc).isoformat(timespec='milliseconds')
                
                last_frame_at = stat.get("last_frame_at")
                frame_is_stale = False
                if last_frame_at:
                    captured = datetime.fromisoformat(last_frame_at)
                    frame_is_stale = (
                        datetime.now(timezone.utc) - captured
                    ).total_seconds() > max(
                        15.0,
                        settings.ai_full_scan_interval_seconds * 3,
                    )

                status = "online"
                if stat.get("file_completed"):
                    status = "completed"
                elif not stat.get("stream_connected"):
                    status = "offline"
                elif stat.get("model_error") or stat.get("vehicle_model_error"):
                    status = "ai_error"
                elif frame_is_stale:
                    status = "stalled"
                    
                # Only log if status changed or it's the first log
                if last_status.get(cam_id) != status:
                    await asyncio.to_thread(
                        database.add_health_log,
                        cam_id,
                        status,
                        now,
                    )
                    last_status[cam_id] = status
            except Exception:
                LOGGER.exception("Health monitor failed for camera %s", cam_id)
        await asyncio.sleep(15)


async def nvr_status_loop() -> None:
    """Cập nhật trạng thái online/offline của từng NVR mỗi 60 giây."""
    while True:
        for nvr in database.list_nvrs():
            try:
                _, writer = await asyncio.wait_for(
                    asyncio.open_connection(nvr["host"], nvr["rtsp_port"]),
                    timeout=4.0,
                )
                status = "online"
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass
            except asyncio.CancelledError:
                raise
            except Exception:
                status = "offline"
            if status != nvr.get("status"):
                await asyncio.to_thread(
                    database.update_nvr_status, nvr["id"], status
                )
        await asyncio.sleep(60)


async def cleanup_orphan_go2rtc_streams() -> None:
    """Xóa các stream go2rtc không còn camera nào tham chiếu.

    go2rtc lưu cấu hình stream bền vững; camera xóa đi mà stream còn lại sẽ
    retry kết nối NVR mỗi ~10s vĩnh viễn, chiếm slot kết nối của đầu ghi.
    """
    cameras = database.list_cameras()
    valid_names = {cam["id"] for cam in cameras} | {
        cam["stream_key"] for cam in cameras if cam.get("stream_key")
    }
    timeout = httpx.Timeout(10.0, connect=4.0)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.get(f"{settings.go2rtc_url}/api/streams")
            response.raise_for_status()
            existing = set(response.json() or {})
    except Exception:
        LOGGER.warning("Skipping go2rtc orphan cleanup: streams API unavailable")
        return
    for name in existing - valid_names:
        try:
            await remove_go2rtc_stream(name)
            LOGGER.info("Removed orphan go2rtc stream %s", name)
        except Exception:
            LOGGER.warning("Failed to remove orphan go2rtc stream %s", name)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await cleanup_orphan_go2rtc_streams()
    cameras = [
        CameraRecord(**camera)
        for camera in database.list_cameras()
    ]
    initializer_task = asyncio.create_task(
        initialize_camera_workers(cameras),
        name="camera-worker-initializer",
    )
    monitor_task = asyncio.create_task(health_monitor_loop())
    nvr_task = asyncio.create_task(nvr_status_loop())
    try:
        yield
    finally:
        initializer_task.cancel()
        monitor_task.cancel()
        nvr_task.cancel()
        await asyncio.gather(
            initializer_task,
            monitor_task,
            nvr_task,
            return_exceptions=True,
        )
        active_workers = list(workers.values())
        workers.clear()
        await asyncio.gather(
            *(asyncio.to_thread(worker.stop) for worker in active_workers),
            return_exceptions=True,
        )
        for p in ffmpeg_processes.values():
            p.terminate()
        closer = getattr(vehicle_detector, "close", None)
        if callable(closer):
            await asyncio.to_thread(closer)


app = FastAPI(
    title="CamAI License Plate Monitor",
    version="1.0.0",
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        return response


app.add_middleware(SecurityHeadersMiddleware)


def _camera_id_is_registered(camera_id: str | None) -> bool:
    if not camera_id:
        return False
    return any(
        camera["id"] == camera_id
        for camera in database.list_cameras()
    )


GO2RTC_PLAYER_ASSETS = frozenset({
    "stream.html",
    "video-stream.js",
    "video-rtc.js",
})


@app.get("/go2rtc/{path:path}", include_in_schema=False)
async def go2rtc_http_proxy(path: str, request: Request) -> Response:
    """Same-origin proxy for go2rtc's player assets and restricted HTTP API."""
    if path not in GO2RTC_PLAYER_ASSETS:
        raise HTTPException(status_code=404, detail="Not found")
    if (
        path == "stream.html"
        and not _camera_id_is_registered(request.query_params.get("src"))
    ):
        raise HTTPException(status_code=404, detail="Camera not found")

    target = f"{settings.go2rtc_url}/{path}"
    if request.url.query:
        target = f"{target}?{request.url.query}"
    try:
        body = await request.body()
        async with httpx.AsyncClient(timeout=30.0) as client:
            upstream = await client.request(
                request.method,
                target,
                content=body,
                headers={
                    "content-type": request.headers.get(
                        "content-type", "application/octet-stream"
                    )
                },
            )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="go2rtc is unavailable") from exc

    response_headers = {}
    for header in ("content-type", "cache-control", "etag", "last-modified"):
        if header in upstream.headers:
            response_headers[header] = upstream.headers[header]
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=response_headers,
    )


@app.websocket("/go2rtc/api/ws")
async def go2rtc_websocket_proxy(client_socket: WebSocket) -> None:
    """Relay go2rtc signaling/media WebSockets without exposing its API port."""
    if not _camera_id_is_registered(client_socket.query_params.get("src")):
        await client_socket.close(code=1008, reason="Camera not found")
        return

    await client_socket.accept()
    target = settings.go2rtc_url.replace("http://", "ws://", 1) + "/api/ws"
    if client_socket.url.query:
        target = f"{target}?{client_socket.url.query}"

    try:
        async with websocket_connect(target, max_size=None) as upstream_socket:
            async def client_to_upstream() -> None:
                while True:
                    message = await client_socket.receive()
                    if message["type"] == "websocket.disconnect":
                        return
                    if message.get("text") is not None:
                        await upstream_socket.send(message["text"])
                    elif message.get("bytes") is not None:
                        await upstream_socket.send(message["bytes"])

            async def upstream_to_client() -> None:
                async for message in upstream_socket:
                    if isinstance(message, str):
                        await client_socket.send_text(message)
                    else:
                        await client_socket.send_bytes(message)

            tasks = {
                asyncio.create_task(client_to_upstream()),
                asyncio.create_task(upstream_to_client()),
            }
            done, pending = await asyncio.wait(
                tasks, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*done, *pending, return_exceptions=True)
    except (OSError, WebSocketDisconnect):
        LOGGER.info("go2rtc WebSocket proxy disconnected")
    finally:
        try:
            await client_socket.close()
        except RuntimeError:
            pass


@app.get("/api/health")
async def health() -> dict:
    go2rtc_online = False
    try:
        async with httpx.AsyncClient(timeout=1.5) as client:
            response = await client.get(f"{settings.go2rtc_url}/api/streams")
            go2rtc_online = response.is_success
    except httpx.HTTPError:
        pass
    
    recognition_statuses = {cam_id: w.status() for cam_id, w in workers.items()}
    return {
        "status": "ok",
        "go2rtc_online": go2rtc_online,
        "recognition": recognition_statuses,
    }


@app.get("/api/config")
def public_config() -> dict:
    return {
        "timezone": settings.app_timezone,
        "cameras": [camera_to_public(camera) for camera in database.list_cameras()],
    }


@app.post("/api/events/clear")
def clear_events() -> dict:
    database.clear_events()
    return {"status": "ok"}

@app.websocket("/api/cameras/{camera_id}/tracking")
async def camera_tracking_ws(websocket: WebSocket, camera_id: str):
    await websocket.accept()
    last_ts = 0
    try:
        while True:
            data = LATEST_TRACKING_DATA.get(camera_id)
            if data and data["ts"] != last_ts:
                last_ts = data["ts"]
                await websocket.send_json(data)
            await asyncio.sleep(0.05) # 20 Hz updates
    except WebSocketDisconnect:
        pass

@app.get("/api/cameras")
def get_cameras() -> dict:
    return {
        "items": [camera_to_public(camera) for camera in database.list_cameras()]
    }

async def create_nvr_camera(
    nvr: NvrRecord,
    channel: int,
    name: str,
    location: str,
    quality: str = "high",
) -> CameraRecord:
    """Đăng ký kênh NVR vào go2rtc rồi lưu camera. Ném lỗi nếu đăng ký hỏng."""
    # subtype 0 = luồng chính (nét, cho AI đọc biển), 1 = luồng phụ.
    subtype = 0 if quality == "high" else 1
    rtsp_url = nvr_live_source(nvr, channel, subtype=subtype)
    stream_key = f"{nvr.id}_{channel}"
    await register_go2rtc_stream(stream_key, rtsp_url)

    cam = CameraRecord(
        id=str(uuid.uuid4()),
        name=name,
        location=location,
        # Worker đọc qua go2rtc, không giữ thông tin đăng nhập NVR.
        rtsp_url=f"rtsp://127.0.0.1:8554/{stream_key}",
        nvr_id=nvr.id,
        channel=channel,
        stream_key=stream_key,
    )
    database.add_camera(cam)
    return cam


@app.post("/api/cameras")
async def add_camera(data: CameraCreate) -> dict:
    if data.nvr_id and data.channel:
        nvr_dict = database.get_nvr(data.nvr_id)
        if not nvr_dict:
            raise HTTPException(status_code=404, detail="NVR not found")
        if any(
            cam.get("nvr_id") == data.nvr_id and cam.get("channel") == data.channel
            for cam in database.list_cameras()
        ):
            raise HTTPException(
                status_code=409,
                detail=f"Kênh {data.channel} của NVR này đã được thêm",
            )
        try:
            cam = await create_nvr_camera(
                NvrRecord(**nvr_dict),
                data.channel,
                data.name,
                data.location,
                data.quality,
            )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail=f"Failed to register NVR stream: {exc}"
            )
    else:
        cam = CameraRecord(
            id=str(uuid.uuid4()),
            name=data.name,
            location=data.location,
            rtsp_url=data.rtsp_url,
        )
        database.add_camera(cam)

    worker = await initialize_camera_worker(cam)
    if worker is None:
        raise HTTPException(
            status_code=503,
            detail="Camera was saved, but its worker failed to start",
        )
    return {"status": "ok", "camera": camera_to_public(asdict(cam))}


@app.put("/api/cameras/{camera_id}")
async def update_camera(camera_id: str, data: CameraUpdate) -> dict:
    camera = database.get_camera(camera_id)
    if not camera:
        raise HTTPException(status_code=404, detail="Camera not found")

    changes = data.model_dump(exclude_unset=True, exclude_none=True)
    enabled = changes.pop("enabled", None)
    if enabled is not None:
        # Lưu vào DB để giữ được sau khi khởi động lại, rồi áp ngay cho worker.
        changes["enabled"] = 1 if enabled else 0
    if changes:
        database.update_camera(camera_id, changes)
    if enabled is not None and camera_id in workers:
        workers[camera_id].set_enabled(enabled)

    updated = database.get_camera(camera_id) or camera
    return {"status": "ok", "camera": camera_to_public(updated)}

import shutil
import uuid

@app.post("/api/cameras/upload")
async def upload_camera(
    name: Annotated[str, Form()],
    location: Annotated[str, Form()],
    video: UploadFile = File(...)
) -> dict:
    camera_id = str(uuid.uuid4())
    video_dir = settings.data_dir / "videos"
    video_dir.mkdir(parents=True, exist_ok=True)
    
    # Save the uploaded file
    file_path = video_dir / f"{camera_id}.mp4"
    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(video.file, buffer)

    # For go2rtc to serve local files dynamically, we push via ffmpeg subprocess
    rtsp_url = f"file:///data/videos/{camera_id}.mp4"
    
    record = CameraRecord(
        id=camera_id,
        name=name,
        location=location,
        rtsp_url=rtsp_url
    )
    database.add_camera(record)

    worker = await initialize_camera_worker(record)
    if worker is None:
        raise HTTPException(
            status_code=503,
            detail="Video was saved, but its worker failed to start",
        )

    return {
        "status": "success",
        "camera": camera_to_public(asdict(record)),
    }

@app.delete("/api/cameras/{camera_id}")
async def delete_camera(camera_id: str) -> dict:
    camera = database.get_camera(camera_id)
    database.delete_camera(camera_id)
    worker = workers.pop(camera_id, None)
    if worker:
        await asyncio.to_thread(worker.stop)

    if camera_id in ffmpeg_processes:
        ffmpeg_processes[camera_id].terminate()
        del ffmpeg_processes[camera_id]

    # Gỡ stream khỏi go2rtc, nếu không entry mồ côi sẽ retry NVR mỗi ~10s mãi mãi.
    stale_names = [camera_id]
    stream_key = (camera or {}).get("stream_key")
    if stream_key and not any(
        cam.get("stream_key") == stream_key for cam in database.list_cameras()
    ):
        # stream_key (nvr_id_channel) có thể dùng chung — chỉ xóa khi hết camera tham chiếu.
        stale_names.append(stream_key)
    for name in stale_names:
        try:
            await remove_go2rtc_stream(name)
        except Exception:
            LOGGER.warning("Failed to remove go2rtc stream %s", name)

    return {"status": "ok"}


@app.get("/api/cameras/{camera_id}/queue")
def get_camera_queue(camera_id: str) -> dict:
    if camera_id not in workers:
        raise HTTPException(status_code=404, detail="Camera not found or not active")
    snapshot = workers[camera_id].get_queue_snapshot()
    return {"status": "ok", "items": snapshot}


@app.get("/api/cameras/{camera_id}/unrecognized")
def get_camera_unrecognized(camera_id: str) -> dict:
    """Xe đã đi qua nhưng AI không đọc được biển số."""
    if camera_id not in workers:
        raise HTTPException(status_code=404, detail="Camera not found or not active")
    return {
        "status": "ok",
        "items": workers[camera_id].get_unrecognized_snapshot(),
    }

def nvr_to_public(nvr: dict, counts: dict[str, int]) -> NvrPublic:
    """Không bao giờ trả mật khẩu ra API."""
    return NvrPublic(
        id=nvr["id"],
        name=nvr["name"],
        vendor=nvr["vendor"],
        host=nvr["host"],
        http_port=nvr["http_port"],
        tcp_port=nvr["tcp_port"],
        rtsp_port=nvr["rtsp_port"],
        username=nvr["username"],
        status=nvr["status"],
        last_seen_at=nvr.get("last_seen_at"),
        camera_count=counts.get(nvr["id"], 0),
    )


@app.get("/api/nvrs", response_model=list[NvrPublic])
def list_nvrs() -> list[NvrPublic]:
    counts = database.count_cameras_by_nvr()
    return [nvr_to_public(n, counts) for n in database.list_nvrs()]


@app.post("/api/nvrs", response_model=NvrPublic)
def create_nvr(data: NvrCreate) -> NvrPublic:
    payload = data.model_dump()
    for existing in database.list_nvrs():
        if (
            existing["host"] == payload["host"]
            and existing["rtsp_port"] == payload["rtsp_port"]
        ):
            raise HTTPException(
                status_code=409,
                detail=f"NVR {payload['host']}:{payload['rtsp_port']} đã tồn tại",
            )
    nvr = NvrRecord(id=str(uuid.uuid4()), status="unknown", **payload)
    database.add_nvr(nvr)
    return nvr_to_public(asdict(nvr), {})


@app.put("/api/nvrs/{nvr_id}", response_model=NvrPublic)
def update_nvr(nvr_id: str, data: NvrUpdate) -> NvrPublic:
    current = database.get_nvr(nvr_id)
    if not current:
        raise HTTPException(status_code=404, detail="NVR not found")

    changes = data.model_dump(exclude_unset=True, exclude_none=True)
    host = changes.get("host", current["host"])
    rtsp_port = changes.get("rtsp_port", current["rtsp_port"])
    for existing in database.list_nvrs():
        if (
            existing["id"] != nvr_id
            and existing["host"] == host
            and existing["rtsp_port"] == rtsp_port
        ):
            raise HTTPException(
                status_code=409, detail=f"NVR {host}:{rtsp_port} đã tồn tại"
            )

    database.update_nvr(nvr_id, changes)
    updated = database.get_nvr(nvr_id) or current
    return nvr_to_public(updated, database.count_cameras_by_nvr())


@app.post("/api/nvrs/{nvr_id}/probe")
async def probe_nvr(nvr_id: str) -> dict:
    """Kiểm tra kết nối tới NVR: mở TCP tới cổng RTSP."""
    nvr_dict = database.get_nvr(nvr_id)
    if not nvr_dict:
        raise HTTPException(status_code=404, detail="NVR not found")
    nvr = NvrRecord(**nvr_dict)

    status = "offline"
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(nvr.host, nvr.rtsp_port), timeout=4.0
        )
        status = "online"
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
    except Exception:
        status = "offline"

    database.update_nvr_status(nvr_id, status)
    return {"id": nvr_id, "status": status, "rtsp_port": nvr.rtsp_port}


@app.delete("/api/nvrs/{nvr_id}")
async def delete_nvr(nvr_id: str, cascade: bool = True) -> dict:
    """Xóa NVR; mặc định xóa luôn camera con để không còn stream mồ côi."""
    if not database.get_nvr(nvr_id):
        raise HTTPException(status_code=404, detail="NVR not found")

    removed = 0
    if cascade:
        for cam in database.list_cameras():
            if cam.get("nvr_id") == nvr_id:
                await delete_camera(cam["id"])
                removed += 1
    database.delete_nvr(nvr_id)
    return {"status": "ok", "cameras_removed": removed}


@app.post("/api/nvrs/{nvr_id}/import")
async def import_nvr_channels(nvr_id: str, data: NvrImportRequest) -> dict:
    """Tạo nhiều camera cùng lúc từ các kênh đã chọn.

    Kênh nào lỗi thì bỏ qua và báo lại, không làm hỏng cả mẻ.
    """
    nvr_dict = database.get_nvr(nvr_id)
    if not nvr_dict:
        raise HTTPException(status_code=404, detail="NVR not found")
    nvr = NvrRecord(**nvr_dict)

    taken = {
        cam.get("channel")
        for cam in database.list_cameras()
        if cam.get("nvr_id") == nvr_id
    }
    created: list[dict] = []
    skipped: list[dict] = []

    for entry in data.channels:
        if entry.channel in taken:
            skipped.append({"channel": entry.channel, "reason": "Đã được thêm"})
            continue
        try:
            cam = await create_nvr_camera(
                nvr,
                entry.channel,
                entry.name or f"{nvr.name} - Kênh {entry.channel}",
                data.location or nvr.name,
                data.quality,
            )
        except Exception as exc:
            skipped.append(
                {"channel": entry.channel, "reason": f"{type(exc).__name__}: {exc}"}
            )
            continue
        taken.add(entry.channel)
        if await initialize_camera_worker(cam) is None:
            LOGGER.warning("Camera %s created but worker failed", cam.id)
        created.append(camera_to_public(asdict(cam)))

    return {
        "status": "ok",
        "created": created,
        "skipped": skipped,
        "created_count": len(created),
    }

@app.post("/api/nvrs/{nvr_id}/discover")
async def discover_nvr(nvr_id: str) -> dict:
    """Dò kênh kèm trạng thái tín hiệu và cờ đã-thêm cho từng kênh.

    Gộp sẵn ba thông tin này để người dùng chọn đúng kênh có hình ngay,
    khỏi phải thử từng kênh một.
    """
    nvr_dict = database.get_nvr(nvr_id)
    if not nvr_dict:
        raise HTTPException(status_code=404, detail="NVR not found")
    nvr = NvrRecord(**nvr_dict)
    try:
        channels = await discover_channels(nvr)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Discovery failed: {exc}")

    numbers = [int(entry["channel"]) for entry in channels]
    try:
        status_map = await probe_nvr_cameras(nvr, numbers)
    except Exception:
        LOGGER.warning("Channel probe failed for NVR %s", nvr_id)
        status_map = {}

    imported = {
        cam.get("channel")
        for cam in database.list_cameras()
        if cam.get("nvr_id") == nvr_id
    }
    enriched = [
        {
            **entry,
            "status": status_map.get(int(entry["channel"]), "unknown"),
            "imported": int(entry["channel"]) in imported,
        }
        for entry in channels
    ]
    return {"nvr_id": nvr.id, "vendor": nvr.vendor, "channels": enriched}

@app.post("/api/nvrs/{nvr_id}/probe-channels")
async def probe_channels(nvr_id: str, data: NvrChannelProbe) -> dict:
    """Dò tín hiệu thật của các kênh qua RTSP.

    Chậm hơn CGI nên tách riêng: giao diện mở danh sách kênh ngay, rồi
    gọi endpoint này để điền trạng thái sau.
    """
    nvr_dict = database.get_nvr(nvr_id)
    if not nvr_dict:
        raise HTTPException(status_code=404, detail="NVR not found")
    status_map = await probe_channels_rtsp(
        NvrRecord(**nvr_dict), data.channels, timeout=data.timeout
    )
    return {"status": "ok", "channels": status_map}


@app.post("/api/nvrs/{nvr_id}/probe-cameras")
async def probe_cameras(nvr_id: str, request: Request) -> dict:
    nvr_dict = database.get_nvr(nvr_id)
    if not nvr_dict:
        raise HTTPException(status_code=404, detail="NVR not found")
    nvr = NvrRecord(**nvr_dict)
    try:
        body = await request.json()
        channels = body.get("channels", [])
        status_map = await probe_nvr_cameras(nvr, channels)
        return status_map
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Probe failed: {exc}")



@app.get("/api/events")
def list_events(
    search: str = Query(default="", max_length=32),
    date_from: str = Query(default="", max_length=40),
    date_to: str = Query(default="", max_length=40),
    camera: str = Query(default="", max_length=100),
    vehicle_type: str = Query(default="", max_length=20),
    limit: int = Query(default=48, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    compact_search = normalize_plate(search) if search else ""
    return database.list_events(
        search=compact_search,
        date_from=date_from,
        date_to=date_to,
        camera=camera,
        vehicle_type=vehicle_type,
        limit=limit,
        offset=offset,
    )


@app.get("/api/stats")
def stats() -> dict:
    try:
        local_zone = ZoneInfo(settings.app_timezone)
    except ZoneInfoNotFoundError:
        local_zone = timezone.utc
    local_now = datetime.now(local_zone)
    today_local = datetime.combine(local_now.date(), time.min, tzinfo=local_zone)
    tomorrow_local = today_local + timedelta(days=1)
    today_start = today_local.astimezone(timezone.utc).isoformat()
    tomorrow_start = tomorrow_local.astimezone(timezone.utc).isoformat()
    return {
        **database.stats(today_start, tomorrow_start),
        "recognition": {cam_id: w.status() for cam_id, w in workers.items()},
    }


@app.post("/api/recognition/{action}")
def recognition_action(action: str) -> dict:
    if action not in {"start", "stop"}:
        raise HTTPException(status_code=404, detail="Unknown recognition action")
    for w in workers.values():
        w.set_enabled(action == "start")
    return {"status": "ok", "action": action}


@app.post("/api/recognize")
async def recognize_image(
    file: Annotated[UploadFile, File(description="JPEG or PNG image")],
) -> dict:
    if file.content_type not in {"image/jpeg", "image/png", "image/webp"}:
        raise HTTPException(status_code=415, detail="Chỉ hỗ trợ ảnh JPEG, PNG hoặc WebP")
    raw = await file.read(settings.upload_max_bytes + 1)
    if len(raw) > settings.upload_max_bytes:
        raise HTTPException(status_code=413, detail="Ảnh lớn hơn giới hạn 10 MB")
    frame = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise HTTPException(status_code=400, detail="Không đọc được dữ liệu ảnh")
    if frame.shape[0] > 8000 or frame.shape[1] > 8000:
        raise HTTPException(status_code=413, detail="Kích thước ảnh vượt quá 8000 px")

    try:
        events, _ = await asyncio.to_thread(
            processor.analyze_image_and_store, frame
        )
    except Exception as exc:
        LOGGER.exception("Manual image recognition failed")
        raise HTTPException(
            status_code=503,
            detail=f"Mô hình nhận diện chưa sẵn sàng: {type(exc).__name__}",
        ) from exc
    return {"count": len(events), "items": events}


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> FileResponse:
    return FileResponse(STATIC_DIR / "favicon.svg", media_type="image/svg+xml")


app.mount("/videos", StaticFiles(directory="/data/videos"), name="videos")
app.mount("/media", StaticFiles(directory=settings.event_dir), name="media")


@app.get("/api/cameras/timeline")
async def get_health_timeline(
    hours: int = Query(default=24, ge=1, le=168),
) -> dict:
    date_from = (
        datetime.now(timezone.utc) - timedelta(hours=hours)
    ).isoformat(timespec="milliseconds")
    camera_ids = list(workers)
    timelines = await asyncio.gather(
        *(
            asyncio.to_thread(
                database.get_health_timeline,
                camera_id,
                date_from,
            )
            for camera_id in camera_ids
        )
    )
    return dict(zip(camera_ids, timelines, strict=True))


def _asset_version() -> str:
    """Vân tay theo thời điểm sửa của app.js/styles.css để phá cache trình duyệt."""
    stamps = []
    for name in ("app.js", "styles.css"):
        try:
            stamps.append(int((STATIC_DIR / name).stat().st_mtime))
        except OSError:
            stamps.append(0)
    return str(max(stamps))


@app.get("/", include_in_schema=False)
def serve_index() -> Response:
    """Gắn ?v=<mtime> vào app.js/styles.css.

    Nếu không có, trình duyệt vẫn dùng JS/CSS cũ sau khi cập nhật, dẫn tới
    giao diện mới nhưng mã cũ -> màn hình trống.
    """
    version = _asset_version()
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    html = html.replace('href="/styles.css"', f'href="/styles.css?v={version}"')
    html = html.replace('src="/app.js"', f'src="/app.js?v={version}"')
    return Response(
        content=html,
        media_type="text/html; charset=utf-8",
        headers={"Cache-Control": "no-cache"},
    )


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
