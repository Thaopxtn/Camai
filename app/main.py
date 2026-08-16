from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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
    CameraBulkAction,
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
    check_nvr_credentials,
    discover_channels,
    probe_channels_rtsp,
    probe_nvr_cameras,
)
from .playback import nvr_live_source, register_go2rtc_stream, remove_go2rtc_stream
from .tunables import BANG_TRA, NHOM_THU_TU, TUNABLES, ep_kieu


# Mức log đặt được từ ngoài (LOG_LEVEL=DEBUG) — có những thứ chỉ đo được khi
# bật DEBUG, ví dụ đếm chuỗi bị bộ lọc định dạng biển vứt bỏ trong lpr.py.
# Trước đây mức này bị đóng cứng ở INFO nên các log DEBUG là mã chết.
logging.basicConfig(
    level=getattr(
        logging,
        os.environ.get("LOG_LEVEL", "INFO").upper(),
        logging.INFO,
    ),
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
    "vietnam_only": settings.ai_vietnam_plates_only,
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


def ap_cai_dat_da_luu() -> None:
    """Áp cài đặt người dùng đã đổi, ĐÈ LÊN biến môi trường.

    Chạy TRƯỚC khi dựng bộ nhận diện: vài tham số (số tiến trình, cỡ ảnh) chỉ
    được đọc lúc khởi tạo, đọc sau thì đổi mà không có tác dụng.
    """
    try:
        luu = database.get_settings_overrides()
    except Exception:
        LOGGER.warning("Không đọc được cài đặt đã lưu; dùng mặc định")
        return
    for khoa, chuoi in luu.items():
        if khoa not in BANG_TRA:
            continue
        try:
            setattr(settings, khoa, ep_kieu(khoa, chuoi))
        except (TypeError, ValueError, KeyError):
            LOGGER.warning("Bỏ qua cài đặt hỏng: %s = %r", khoa, chuoi)


ap_cai_dat_da_luu()
vehicle_detector, engine = build_ai_backends()
processor = EventProcessor(settings, database, engine)
workers: dict[str, RecognitionWorker] = {}
ffmpeg_processes: dict[str, subprocess.Popen] = {}
STATIC_DIR = Path(__file__).parent / "static"
# Lý do đọc được của lần chẩn đoán gần nhất từng đầu ghi. Chỉ giữ trong bộ nhớ:
# đây là thông tin của phiên chạy hiện tại, khởi động lại thì kiểm tra lại.
NVR_STATUS_DETAIL: dict[str, str] = {}


@dataclass(slots=True)
class CameraWatchdogState:
    """Trạng thái supervisor giữ ngoài worker để còn tồn tại qua lần restart."""

    worker_identity: int = 0
    observed_at: float = 0.0
    unhealthy_since: float | None = None
    stable_since: float | None = None
    restart_count: int = 0
    consecutive_restarts: int = 0
    next_restart_at: float = 0.0
    restarting: bool = False
    last_restart_at: str | None = None
    last_restart_reason: str | None = None
    last_restart_result: str | None = None


CAMERA_WATCHDOG_STATES: dict[str, CameraWatchdogState] = {}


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


async def go2rtc_stream_names() -> set[str]:
    """Tên các luồng go2rtc đang có. Hỏng thì trả rỗng, đừng chặn khởi động."""
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=4.0)) as client:
            response = await client.get(f"{settings.go2rtc_url}/api/streams")
            response.raise_for_status()
            return set(response.json() or {})
    except Exception:
        LOGGER.warning("Không đọc được danh sách luồng go2rtc")
        return set()


async def ensure_nvr_source_stream(camera: CameraRecord) -> None:
    """Dựng lại luồng gốc từ NVR nếu go2rtc đã mất nó.

    Luồng stream_key (mang thông tin đăng nhập NVR) chỉ được tạo LÚC THÊM
    camera. go2rtc giữ luồng trong bộ nhớ, nên nó khởi động lại là toàn bộ luồng
    gốc biến mất — luồng mang tên camera vẫn còn nhưng trỏ vào một luồng không
    tồn tại, go2rtc báo "wrong response on DESCRIBE" và MỌI camera của đầu ghi
    chết cho tới khi xoá đi thêm lại từng cái.
    """
    if not (camera.nvr_id and camera.channel and camera.stream_key):
        return
    nvr_dict = await asyncio.to_thread(database.get_nvr, camera.nvr_id)
    if not nvr_dict:
        return
    source = nvr_live_source(
        NvrRecord(**nvr_dict),
        int(camera.channel),
        subtype=_subtype_of(camera.quality),
    )
    await register_go2rtc_stream(camera.stream_key, source)
    LOGGER.info("Dựng lại luồng gốc %s cho camera %s", camera.stream_key, camera.id)


async def restore_missing_source_streams(cameras: list[CameraRecord]) -> int:
    """Dựng lại những luồng gốc mà go2rtc đã mất.

    Chạy NỀN, song song với việc khởi động worker: hỏi danh sách luồng là một
    yêu cầu HTTP, để nó chặn khởi động thì camera phải chờ mới lên được.
    """
    existing = await go2rtc_stream_names()
    if not existing:
        return 0
    restored = 0
    for camera in cameras:
        if not camera.stream_key or camera.stream_key in existing:
            continue
        try:
            await ensure_nvr_source_stream(camera)
            restored += 1
        except Exception:
            LOGGER.warning(
                "Không dựng lại được luồng gốc cho camera %s", camera.id
            )
    return restored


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


def _camera_watchdog_reason(
    camera: CameraRecord,
    stat: dict,
    state: CameraWatchdogState,
    *,
    now_monotonic: float,
    now_utc: datetime,
    stall_seconds: float,
    startup_grace_seconds: float,
) -> str | None:
    """Trả lý do cần restart, hoặc None khi worker vẫn đang tự phục hồi được."""
    if (
        not settings.ai_watchdog_enabled
        or not settings.ai_enabled
        or not bool(camera.enabled)
        or camera.rtsp_url.startswith("file://")
        or stat.get("file_completed")
        or stat.get("enabled") is False
        or state.restarting
    ):
        return None

    observed_for = max(0.0, now_monotonic - state.observed_at)
    if not stat:
        if observed_for >= startup_grace_seconds:
            return "worker_missing"
        return None

    if not stat.get("running") and observed_for >= min(15.0, startup_grace_seconds):
        return "worker_stopped"

    last_frame_at = stat.get("last_frame_at")
    if last_frame_at:
        try:
            captured = datetime.fromisoformat(last_frame_at)
            if captured.tzinfo is None:
                captured = captured.replace(tzinfo=timezone.utc)
            if (now_utc - captured).total_seconds() >= stall_seconds:
                return "frames_stalled"
        except (TypeError, ValueError):
            if observed_for >= startup_grace_seconds:
                return "invalid_frame_timestamp"
        return None

    if observed_for >= startup_grace_seconds:
        return "no_initial_frame"
    return None


def _camera_watchdog_backoff(state: CameraWatchdogState) -> float:
    base = float(settings.ai_watchdog_backoff_seconds)
    maximum = float(settings.ai_watchdog_max_backoff_seconds)
    exponent = max(0, min(state.consecutive_restarts - 1, 10))
    return min(maximum, base * (2**exponent))


def _watchdog_public_status(
    camera_id: str, *, now_monotonic: float | None = None
) -> dict:
    state = CAMERA_WATCHDOG_STATES.get(camera_id)
    if state is None:
        return {
            "enabled": bool(settings.ai_watchdog_enabled),
            "restarting": False,
            "restart_count": 0,
            "last_restart_at": None,
            "last_restart_reason": None,
            "last_restart_result": None,
            "retry_in_seconds": 0.0,
        }
    if now_monotonic is None:
        try:
            now_monotonic = asyncio.get_running_loop().time()
        except RuntimeError:
            now_monotonic = state.next_restart_at
    return {
        "enabled": bool(settings.ai_watchdog_enabled),
        "restarting": state.restarting,
        "restart_count": state.restart_count,
        "last_restart_at": state.last_restart_at,
        "last_restart_reason": state.last_restart_reason,
        "last_restart_result": state.last_restart_result,
        "retry_in_seconds": round(
            max(0.0, state.next_restart_at - now_monotonic), 1
        ),
    }


async def _restart_stalled_camera(
    camera: CameraRecord,
    reason: str,
    state: CameraWatchdogState,
) -> None:
    """Dọn decoder/go2rtc và dựng lại đúng một camera đang treo."""
    loop = asyncio.get_running_loop()
    state.restarting = True
    state.restart_count += 1
    state.consecutive_restarts += 1
    state.last_restart_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    state.last_restart_reason = reason
    state.last_restart_result = "running"
    delay = _camera_watchdog_backoff(state)
    state.next_restart_at = loop.time() + delay
    LOGGER.warning(
        "camera_watchdog_restart camera_id=%s reason=%s attempt=%s backoff_seconds=%.1f",
        camera.id,
        reason,
        state.restart_count,
        delay,
    )

    try:
        old_worker = workers.pop(camera.id, None)
        if old_worker is not None:
            old_worker.set_enabled(False)
            await asyncio.to_thread(old_worker.stop)

        # Xoá cả alias lẫn nguồn NVR sau khi worker đã ngắt. Việc PUT đè URL
        # không đóng producer cũ của go2rtc; producer treo có thể tiếp tục giữ
        # cổng/phiên cũ mãi dù cấu hình mới đã đúng.
        names = [camera.id]
        if camera.stream_key:
            names.append(camera.stream_key)
        for name in names:
            try:
                await remove_go2rtc_stream(name)
            except Exception:
                LOGGER.warning(
                    "camera_watchdog_stream_remove_failed camera_id=%s stream=%s",
                    camera.id,
                    name,
                )
        await asyncio.sleep(0.25)

        current = await asyncio.to_thread(database.get_camera, camera.id)
        if not current or not bool(current.get("enabled")):
            state.last_restart_result = "cancelled"
            return
        camera = CameraRecord(**current)
        if camera.stream_key:
            await ensure_nvr_source_stream(camera)

        worker = await initialize_camera_worker(camera)
        if worker is None:
            raise RuntimeError("worker initialization returned no worker")

        state.worker_identity = id(worker)
        state.observed_at = loop.time()
        state.unhealthy_since = None
        state.stable_since = None
        state.last_restart_result = "success"
        LOGGER.info(
            "camera_watchdog_recovered camera_id=%s attempt=%s",
            camera.id,
            state.restart_count,
        )
    except asyncio.CancelledError:
        state.last_restart_result = "cancelled"
        raise
    except Exception as exc:
        state.last_restart_result = "failed"
        LOGGER.exception(
            "camera_watchdog_restart_failed camera_id=%s reason=%s error_type=%s",
            camera.id,
            reason,
            type(exc).__name__,
        )
    finally:
        state.restarting = False


async def health_monitor_loop():
    last_status: dict[str, str] = {}
    while True:
        loop = asyncio.get_running_loop()
        now_monotonic = loop.time()
        now_utc = datetime.now(timezone.utc)
        camera_rows = await asyncio.to_thread(database.list_cameras)
        cameras = {row["id"]: CameraRecord(**row) for row in camera_rows}
        restart_jobs = []

        for cam_id, camera in cameras.items():
            try:
                worker = workers.get(cam_id)
                stat = worker.status() if worker is not None else {}
                state = CAMERA_WATCHDOG_STATES.setdefault(
                    cam_id,
                    CameraWatchdogState(
                        worker_identity=id(worker) if worker is not None else 0,
                        observed_at=now_monotonic,
                    ),
                )
                identity = id(worker) if worker is not None else 0
                if state.worker_identity != identity and not state.restarting:
                    state.worker_identity = identity
                    state.observed_at = now_monotonic
                    state.unhealthy_since = None
                    state.stable_since = None

                now = now_utc.isoformat(timespec="milliseconds")
                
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

                reason = _camera_watchdog_reason(
                    camera,
                    stat,
                    state,
                    now_monotonic=now_monotonic,
                    now_utc=now_utc,
                    stall_seconds=float(settings.ai_watchdog_stall_seconds),
                    startup_grace_seconds=float(
                        settings.ai_watchdog_startup_grace_seconds
                    ),
                )
                if reason is None:
                    state.unhealthy_since = None
                    if stat.get("stream_connected") and last_frame_at:
                        if state.stable_since is None:
                            state.stable_since = now_monotonic
                        elif (
                            now_monotonic - state.stable_since
                            >= float(settings.ai_watchdog_stall_seconds)
                        ):
                            state.consecutive_restarts = 0
                            state.next_restart_at = 0.0
                    continue

                state.stable_since = None
                if state.unhealthy_since is None:
                    state.unhealthy_since = now_monotonic
                if not state.restarting and now_monotonic >= state.next_restart_at:
                    state.restarting = True
                    restart_jobs.append(
                        _restart_stalled_camera(camera, reason, state)
                    )
            except Exception:
                LOGGER.exception("Health monitor failed for camera %s", cam_id)

        deleted_ids = set(CAMERA_WATCHDOG_STATES) - set(cameras)
        for cam_id in deleted_ids:
            CAMERA_WATCHDOG_STATES.pop(cam_id, None)
            last_status.pop(cam_id, None)

        if restart_jobs:
            limiter = asyncio.Semaphore(
                int(settings.ai_watchdog_max_parallel_restarts)
            )

            async def restart_with_limit(job) -> None:
                async with limiter:
                    await job

            await asyncio.gather(
                *(restart_with_limit(job) for job in restart_jobs),
                return_exceptions=True,
            )
        await asyncio.sleep(15)


async def nvr_status_loop() -> None:
    """Chẩn đoán từng đầu ghi mỗi 60 giây."""
    while True:
        # to_thread: truy vấn SQLite là mã ĐỒNG BỘ, gọi thẳng trên vòng lặp thì
        # chặn mọi yêu cầu HTTP khác. Đo được nó giữ vòng lặp 0,4-0,6s khi cơ sở
        # dữ liệu đang bị ghi song song (WAL) — lần ghi trạng thái bên dưới đã
        # dùng to_thread từ trước, chỉ lần đọc này bị bỏ sót.
        for nvr in await asyncio.to_thread(database.list_nvrs):
            try:
                status, detail = await _diagnose_nvr(NvrRecord(**nvr))
            except asyncio.CancelledError:
                raise
            except Exception:
                status, detail = "offline", "Không kiểm tra được đầu ghi."
            NVR_STATUS_DETAIL[nvr["id"]] = detail
            if status != nvr.get("status"):
                await asyncio.to_thread(
                    database.update_nvr_status, nvr["id"], status
                )
        await asyncio.sleep(60)


async def cleanup_orphan_go2rtc_streams() -> int:
    """Xóa các stream go2rtc không còn camera nào tham chiếu.

    go2rtc lưu cấu hình stream bền vững; camera xóa đi mà stream còn lại sẽ
    retry kết nối NVR mỗi ~10s vĩnh viễn, chiếm slot kết nối của đầu ghi.
    """
    # Cùng lý do như nvr_status_loop: đọc SQLite là mã đồng bộ, không để nó giữ
    # vòng lặp sự kiện.
    cameras = await asyncio.to_thread(database.list_cameras)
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
        return 0
    removed = 0
    for name in existing - valid_names:
        try:
            await remove_go2rtc_stream(name)
            removed += 1
            LOGGER.info("Removed orphan go2rtc stream %s", name)
        except Exception:
            LOGGER.warning("Failed to remove orphan go2rtc stream %s", name)
    return removed


@asynccontextmanager
async def lifespan(_: FastAPI):
    cameras = [
        CameraRecord(**camera)
        # to_thread: quét toàn bảng, chạy TRƯỚC khi ứng dụng phục vụ được gì.
        for camera in await asyncio.to_thread(database.list_cameras)
    ]
    # THỨ TỰ TẠO TÁC VỤ LÀ THỨ TỰ ĐƯỢC CHẠY, nên đưa camera lên trước mọi việc
    # khác: đo được nếu xếp dọn dẹp trước thì camera phải chờ 0,74-0,93s, vì lần
    # dựng httpx.AsyncClient đầu tiên là mã đồng bộ và giữ vòng lặp.
    initializer_task = asyncio.create_task(
        initialize_camera_workers(cameras),
        name="camera-worker-initializer",
    )
    monitor_task = asyncio.create_task(health_monitor_loop())
    nvr_task = asyncio.create_task(nvr_status_loop())
    restore_task = asyncio.create_task(restore_missing_source_streams(cameras))
    # KHÔNG await: dọn luồng mồ côi là một yêu cầu HTTP tới go2rtc, riêng phần
    # chờ kết nối đã tới 4 giây. Đây là việc dọn dẹp, không phải điều kiện để
    # chạy, nên cho xuống cuối hàng và chạy nền.
    cleanup_task = asyncio.create_task(cleanup_orphan_go2rtc_streams())
    try:
        yield
    finally:
        cleanup_task.cancel()
        restore_task.cancel()
        initializer_task.cancel()
        monitor_task.cancel()
        nvr_task.cancel()
        await asyncio.gather(
            cleanup_task,
            restore_task,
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


async def _camera_id_is_registered(camera_id: str | None) -> bool:
    """Kiểm tra một camera có tồn tại không, cho các handler bất đồng bộ.

    Hai điểm sửa so với bản cũ: dùng get_camera (tra theo khoá chính) thay vì
    quét CẢ BẢNG rồi so từng dòng, và đẩy sang luồng khác vì SQLite là mã đồng
    bộ — đây là đường chạy mỗi lần mở trình phát, không được giữ vòng lặp.
    """
    if not camera_id:
        return False
    camera = await asyncio.to_thread(database.get_camera, camera_id)
    return camera is not None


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
        and not await _camera_id_is_registered(request.query_params.get("src"))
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
    if not await _camera_id_is_registered(client_socket.query_params.get("src")):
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
    
    loop_now = asyncio.get_running_loop().time()
    recognition_statuses = {}
    for cam_id, worker in workers.items():
        stat = worker.status()
        stat["watchdog"] = _watchdog_public_status(
            cam_id, now_monotonic=loop_now
        )
        recognition_statuses[cam_id] = stat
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

def _subtype_of(quality: str | None) -> int:
    """subtype 0 = luồng chính (nét, cho AI đọc biển), 1 = luồng phụ."""
    return 1 if quality == "sub" else 0


def _nvr_cameras(nvr_id: str) -> list[dict]:
    return [cam for cam in database.list_cameras() if cam.get("nvr_id") == nvr_id]


async def repair_nvr_streams(nvr: NvrRecord) -> dict:
    """Dựng lại toàn bộ luồng của một đầu ghi theo thông tin đăng nhập HIỆN TẠI.

    Vì sao cần: URL RTSP kèm tài khoản/mật khẩu được nhúng thẳng vào cấu hình
    go2rtc lúc thêm camera. Đổi mật khẩu hay đổi cổng đầu ghi chỉ ghi vào cơ sở
    dữ liệu, còn go2rtc vẫn giữ URL cũ — mọi camera của đầu ghi đó chết lặng
    cho tới khi xoá đi thêm lại từng cái. Hàm này ghi đè lại đúng URL, dọn
    luồng mồ côi và bật lại worker đã chết.
    """
    cameras = _nvr_cameras(nvr.id)
    report = {
        "streams_reregistered": 0,
        "workers_restarted": 0,
        "orphans_removed": 0,
        "failures": [],
    }

    for cam in cameras:
        channel = cam.get("channel")
        stream_key = cam.get("stream_key")
        if not channel or not stream_key:
            continue
        try:
            source = nvr_live_source(nvr, int(channel), subtype=_subtype_of(cam.get("quality")))
            await register_go2rtc_stream(stream_key, source)
            # Luồng thứ hai mang TÊN camera, trỏ ngược vào go2rtc — worker đọc
            # qua tên này nên thiếu nó là camera không lên dù kênh vẫn tốt.
            await register_go2rtc_stream(cam["id"], cam["rtsp_url"])
            report["streams_reregistered"] += 1
        except Exception as exc:
            report["failures"].append(
                {"camera": cam.get("name", cam["id"]), "reason": f"{type(exc).__name__}: {exc}"}
            )
            continue

        worker = workers.get(cam["id"])
        if worker is None or not worker.status().get("running"):
            if worker is not None:
                await asyncio.to_thread(worker.stop)
                workers.pop(cam["id"], None)
            if await initialize_camera_worker(CameraRecord(**cam)) is not None:
                report["workers_restarted"] += 1

    report["orphans_removed"] = await cleanup_orphan_go2rtc_streams()
    return report


async def create_nvr_camera(
    nvr: NvrRecord,
    channel: int,
    name: str,
    location: str,
    quality: str = "high",
) -> CameraRecord:
    """Đăng ký kênh NVR vào go2rtc rồi lưu camera. Ném lỗi nếu đăng ký hỏng."""
    rtsp_url = nvr_live_source(nvr, channel, subtype=_subtype_of(quality))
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
        quality="sub" if quality == "sub" else "high",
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
    # Dò chữ in chìm ở NỀN, không chặn lời gọi thêm camera: phải chờ luồng lên
    # hình rồi lấy vài khung cách nhau, tổng cộng hơn chục giây.
    asyncio.create_task(_auto_detect_ignore_regions(cam.id))
    return {"status": "ok", "camera": camera_to_public(asdict(cam))}


async def _fetch_frame(camera_id: str, width: int = 1920) -> "np.ndarray | None":
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=3.0)) as client:
            res = await client.get(
                f"{settings.go2rtc_url}/api/frame.jpeg",
                params={"src": camera_id, "width": width},
            )
        if not res.is_success or not res.content:
            return None
        return cv2.imdecode(
            np.frombuffer(res.content, np.uint8), cv2.IMREAD_COLOR
        )
    except (httpx.HTTPError, ValueError):
        return None


def _iou(a: tuple, b: tuple) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    giao = max(0, x2 - x1) * max(0, y2 - y1)
    if giao <= 0:
        return 0.0
    dt_a = max(0, a[2] - a[0]) * max(0, a[3] - a[1])
    dt_b = max(0, b[2] - b[0]) * max(0, b[3] - b[1])
    return giao / float(dt_a + dt_b - giao)


async def detect_text_regions(
    camera_id: str, *, so_khung: int = 6, cach_nhau: float = 1.5
) -> list[list[list[float]]]:
    """Tìm chữ IN CHÌM bằng tính ĐỨNG YÊN, không dùng bộ dò biển.

    Đã thử dùng bộ dò biển và HỎNG: chữ in chìm có tỉ lệ ~10:1 (đo trên camera
    thật: "TDP CHO 2 - MEDIAMART" khoảng 520x50px) còn mô hình được huấn luyện
    cho biển tỉ lệ 1,4-5, nên nó chỉ bắt được vài ký tự lẻ. Quét cả khung cho
    đúng 0 kết quả, quét theo ô 480px cũng 0 kết quả sau 10,9 giây.

    Đặc tính dùng được là chữ in chìm ĐỨNG YÊN TUYỆT ĐỐI qua mọi khung, trong
    khi đường, cây, xe đều đổi. Lấy nhiều khung cách nhau rồi tìm chỗ vừa
    KHÔNG ĐỔI vừa NHIỀU CẠNH (chữ có nhiều nét; mặt đường tĩnh thì nhẵn).

    Chỉ xét dải TRÊN và DƯỚI khung hình: chữ in chìm luôn nằm ở rìa, còn giữa
    khung là đường xe chạy — khoanh nhầm vào đó sẽ chặn mất biển thật, mà lỗi
    đó thì im lặng và rất khó phát hiện.
    """
    khung_list: list[Any] = []
    for lan in range(so_khung):
        if lan:
            await asyncio.sleep(cach_nhau)
        khung = await _fetch_frame(camera_id)
        if khung is not None and khung.size:
            khung_list.append(cv2.cvtColor(khung, cv2.COLOR_BGR2GRAY))
    if len(khung_list) < 3:
        return []
    if len({k.shape for k in khung_list}) != 1:
        return []

    def _tim() -> list[list[list[float]]]:
        chong = np.stack(khung_list).astype(np.float32)
        H, W = chong.shape[1], chong.shape[2]
        # 1. Chỗ KHÔNG ĐỔI qua thời gian.
        dung_yen = chong.std(axis=0) < 3.0
        # 2. Trong đó, chỗ NHIỀU CẠNH mới là chữ; mặt đường tĩnh thì nhẵn.
        tb = chong.mean(axis=0).astype(np.uint8)
        canh = cv2.Laplacian(tb, cv2.CV_32F)
        mat_na = ((np.abs(canh) > 18.0) & dung_yen).astype(np.uint8) * 255
        # 3. Chỉ giữ dải trên và dưới; giữa khung là đường xe chạy.
        bien = max(8, int(H * 0.15))
        mat_na[bien:H - bien, :] = 0
        # 4. Nối các ký tự rời thành DÒNG chữ.
        mat_na = cv2.morphologyEx(
            mat_na, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (41, 9))
        )
        so, _, thong_ke, _ = cv2.connectedComponentsWithStats(mat_na, 8)
        ra: list[list[list[float]]] = []
        for i in range(1, so):
            x, y, w, h, dt = thong_ke[i]
            # Bỏ đốm nhiễu và bỏ vệt dài choán cả bề ngang (thường là mép mái,
            # dây điện tĩnh — không phải chữ).
            if dt < 900 or w < 60 or h < 12 or w > W * 0.75:
                continue
            if not 2.0 <= w / float(h) <= 20.0:
                continue
            ra.append(
                [
                    [max(0.0, (x - w * 0.06) / W), max(0.0, (y - h * 0.25) / H)],
                    [min(1.0, (x + w * 1.06) / W), max(0.0, (y - h * 0.25) / H)],
                    [min(1.0, (x + w * 1.06) / W), min(1.0, (y + h * 1.25) / H)],
                    [max(0.0, (x - w * 0.06) / W), min(1.0, (y + h * 1.25) / H)],
                ]
            )
        ra.sort(key=lambda p: -(p[1][0] - p[0][0]) * (p[2][1] - p[1][1]))
        return ra[:12]

    return await asyncio.to_thread(_tim)


async def _auto_detect_ignore_regions(camera_id: str) -> None:
    """Chạy một lần lúc mới thêm camera. Không đè lên vùng người dùng đã vẽ."""
    try:
        # Chờ luồng lên hình; go2rtc còn phải kết nối tới đầu ghi.
        await asyncio.sleep(12.0)
        camera = database.get_camera(camera_id)
        if not camera or camera.get("ignore_polygons"):
            return
        vung = await detect_text_regions(camera_id)
        if not vung:
            return
        # CỐ Ý KHÔNG TỰ LƯU. Bộ dò hiện còn sai cả hai chiều, đo trên camera
        # thật (TDP CHO 2 - MEDIAMART, 2026-08-09):
        #   - Bắt thừa: trả 3 vùng phủ x 0,00-0,89 ở dải dưới, trong khi dòng
        #     chữ thật chỉ ở x 0,03-0,30. Nó bắt cả VỈA HÈ LÁT GẠCH — cũng
        #     đứng yên, cũng nhiều cạnh.
        #   - Bỏ sót: đồng hồ "2026-08-09 15:50:30" có phần GIÂY đổi liên tục
        #     nên trượt tiêu chí đứng yên.
        # Vùng bắt thừa phủ gần hết đáy khung, đúng chỗ xe chạy qua. Tự áp sẽ
        # chặn mất biển thật mà không báo gì — loại lỗi khó phát hiện nhất.
        # Vì vậy chỉ GỢI Ý, để người dùng bấm "Tự dò chữ" rồi tự duyệt.
        LOGGER.info(
            "Camera %s: dò thử thấy %d vùng chữ in chìm; KHÔNG tự áp, "
            "vào trang cài đặt bấm 'Tự dò chữ' để xem và duyệt",
            camera_id,
            len(vung),
        )
    except Exception:
        LOGGER.warning("Không tự dò được vùng chữ cho %s", camera_id, exc_info=True)


@app.get("/api/settings")
async def get_app_settings() -> dict:
    """Danh mục tham số chỉnh được, kèm giá trị hiện tại và hướng dẫn."""
    luu = await asyncio.to_thread(database.get_settings_overrides)
    muc = []
    for goc in TUNABLES:
        m = dict(goc)
        m["gia_tri"] = getattr(settings, goc["khoa"], None)
        # "Đã đổi" khác "khác mặc định": người dùng cần biết cái nào do MÌNH
        # đặt để còn trả về nguyên trạng.
        m["da_doi"] = goc["khoa"] in luu
        muc.append(m)
    return {"status": "ok", "nhom": NHOM_THU_TU, "items": muc}


@app.put("/api/settings")
async def update_app_settings(data: dict) -> dict:
    """Lưu và áp ngay. Tham số cần dựng lại tiến trình con thì báo rõ."""
    if "thay_doi" not in data:
        raise HTTPException(status_code=422, detail="Missing thay_doi object")
    doi = data.get("thay_doi") or {}
    if not isinstance(doi, dict):
        raise HTTPException(status_code=400, detail="thay_doi phải là object")
    da_ap: list[str] = []
    can_khoi_dong_lai = False
    for khoa, gia_tri in doi.items():
        if khoa not in BANG_TRA:
            raise HTTPException(status_code=400, detail=f"Không có tham số {khoa}")
        try:
            sach = ep_kieu(khoa, gia_tri)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"Giá trị không hợp lệ cho {khoa}")
        setattr(settings, khoa, sach)
        await asyncio.to_thread(database.set_setting_override, khoa, str(sach))
        da_ap.append(khoa)
        if BANG_TRA[khoa].get("can_khoi_dong_lai"):
            can_khoi_dong_lai = True
    return {
        "status": "ok",
        "da_ap": da_ap,
        "can_khoi_dong_lai": can_khoi_dong_lai,
    }


@app.delete("/api/settings/{khoa}")
async def reset_app_setting(khoa: str) -> dict:
    """Trả một tham số về mặc định. Có hiệu lực sau khi khởi động lại."""
    if khoa not in BANG_TRA:
        raise HTTPException(status_code=404, detail="Không có tham số này")
    await asyncio.to_thread(database.clear_setting_override, khoa)
    return {"status": "ok", "can_khoi_dong_lai": True}


@app.get("/api/selftest")
async def selftest_metrics() -> dict:
    """Thông số gọn để TỰ KIỂM TRA sau khi chỉnh cài đặt.

    Gom sẵn đúng những con số cần nhìn khi thử một thay đổi, thay vì bắt người
    dùng tự lọc từ /api/stats: sản lượng (mục tiêu thật), hàng đợi và độ trễ
    (dấu hiệu quá tải), số xe (để chuẩn hoá — lưu lượng thay đổi giữa các lần
    đo là nguồn nhầm lẫn lớn nhất khi so sánh).
    """
    def _dem() -> tuple[int, int]:
        import sqlite3
        from datetime import datetime as _dt
        db = sqlite3.connect(f"file:{settings.database_path}?mode=ro", uri=True)
        tz = ZoneInfo("Asia/Ho_Chi_Minh")
        now = _dt.now(tz)
        p1 = p5 = 0
        for (t,) in db.execute(
            "SELECT captured_at FROM events ORDER BY id DESC LIMIT 3000"
        ):
            try:
                d = _dt.fromisoformat(t).astimezone(tz)
            except (TypeError, ValueError):
                continue
            giay = (now - d).total_seconds()
            if giay < 60:
                p1 += 1
            if giay < 300:
                p5 += 1
        return p1, p5

    phut1, phut5 = await asyncio.to_thread(_dem)
    cams = await asyncio.to_thread(database.list_cameras)
    ten = {c["id"]: c["name"] for c in cams}
    hang = []
    for cid, w in workers.items():
        st = w.status()
        if not st.get("enabled"):
            continue
        hang.append(
            {
                "camera": ten.get(cid, cid),
                "hang_doi": st.get("queue_size", 0),
                "xe": st.get("tracked_vehicles", 0),
                "ocr_ms": round(st.get("inference_ms") or 0),
                "luot_moi_phut": round((st.get("fps", {}).get("ai") or 0) * 60),
                "fps_cam": st.get("fps", {}).get("cam", 0),
                "roi_khung": st.get("fps", {}).get("drops", 0),
                "luong": bool(st.get("stream_connected")),
                "loi": st.get("last_error"),
            }
        )
    hang.sort(key=lambda x: -x["hang_doi"])
    return {
        "status": "ok",
        "san_luong": {"phut_qua": phut1, "trung_binh_5_phut": round(phut5 / 5, 1)},
        "tong": {
            "hang_doi": sum(x["hang_doi"] for x in hang),
            "xe": sum(x["xe"] for x in hang),
            "roi_khung": round(sum(x["roi_khung"] for x in hang), 1),
            "luot_moi_phut": sum(x["luot_moi_phut"] for x in hang),
            "camera_co_luong": sum(1 for x in hang if x["luong"]),
            "tong_camera": len(hang),
        },
        "camera": hang,
    }


@app.get("/settings", include_in_schema=False)
async def settings_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "settings.html")


@app.post("/api/cameras/{camera_id}/detect-text-regions")
async def api_detect_text_regions(camera_id: str) -> dict:
    """Dò lại vùng chữ in chìm theo yêu cầu; TRẢ VỀ để người dùng duyệt.

    Không tự lưu: vùng bỏ qua chặn hẳn việc nhận diện ở đó, nên phải để người
    dùng nhìn thấy trước khi áp.
    """
    if not database.get_camera(camera_id):
        raise HTTPException(status_code=404, detail="Camera not found")
    if camera_id not in workers:
        raise HTTPException(status_code=503, detail="Camera chưa chạy")
    return {"status": "ok", "regions": await detect_text_regions(camera_id)}


@app.put("/api/cameras/{camera_id}")
async def update_camera(camera_id: str, data: CameraUpdate) -> dict:
    camera = database.get_camera(camera_id)
    if not camera:
        raise HTTPException(status_code=404, detail="Camera not found")

    # exclude_none=False cho riêng roi_polygon: gửi [] nghĩa là XOÁ vùng riêng
    # để quay về mặc định, không phải "bỏ qua trường này".
    changes = data.model_dump(exclude_unset=True, exclude_none=True)
    enabled = changes.pop("enabled", None)
    if enabled is not None:
        # Lưu vào DB để giữ được sau khi khởi động lại, rồi áp ngay cho worker.
        changes["enabled"] = 1 if enabled else 0

    roi_changed = "roi_polygon" in changes
    if roi_changed:
        points = changes["roi_polygon"]
        changes["roi_polygon"] = json.dumps(points) if points else None

    # Vùng bỏ qua cũng chỉ được worker đọc lúc khởi tạo, nên phải dựng lại y
    # như vùng nhận diện — nếu không, người dùng vẽ xong tưởng đã áp.
    ignore_changed = "ignore_polygons" in changes
    if ignore_changed:
        groups = changes["ignore_polygons"]
        changes["ignore_polygons"] = json.dumps(groups) if groups else None

    if changes:
        database.update_camera(camera_id, changes)
    if enabled is not None and camera_id in workers:
        workers[camera_id].set_enabled(enabled)

    updated = database.get_camera(camera_id) or camera

    # Worker đọc vùng nhận diện lúc khởi tạo nên phải dựng lại thì mới có hiệu
    # lực; không làm thì người dùng vẽ xong tưởng đã áp mà thực tế vẫn vùng cũ.
    if (roi_changed or ignore_changed) and camera_id in workers:
        old = workers.pop(camera_id)
        await asyncio.to_thread(old.stop)
        await initialize_camera_worker(CameraRecord(**updated))

    return {"status": "ok", "camera": camera_to_public(updated)}


@app.post("/api/cameras/bulk")
async def bulk_update_cameras(data: CameraBulkAction) -> dict:
    """Áp một thao tác cho nhiều camera đã chọn.

    Làm ở phía máy chủ thay vì để trình duyệt bắn từng yêu cầu: chọn cả 19
    camera là 19 lượt gọi chồng nhau, đủ làm nghẽn khâu chuyển tiếp cổng.
    Camera nào lỗi thì bỏ qua và báo lại, không làm hỏng cả mẻ.
    """
    if data.action == "location" and not data.location:
        raise HTTPException(status_code=422, detail="Thiếu vị trí mới")

    affected = 0
    failed: list[dict] = []
    for camera_id in data.ids:
        camera = database.get_camera(camera_id)
        if not camera:
            failed.append({"id": camera_id, "reason": "Không còn tồn tại"})
            continue
        try:
            if data.action == "delete":
                await delete_camera(camera_id)
            elif data.action == "location":
                database.update_camera(camera_id, {"location": data.location})
            else:
                enabled = data.action == "enable"
                database.update_camera(camera_id, {"enabled": 1 if enabled else 0})
                if camera_id in workers:
                    workers[camera_id].set_enabled(enabled)
            affected += 1
        except Exception as exc:
            failed.append(
                {"id": camera_id, "reason": f"{type(exc).__name__}: {exc}"}
            )

    return {"status": "ok", "affected": affected, "failed": failed}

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
    if not camera:
        raise HTTPException(status_code=404, detail="Camera not found")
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

def nvr_to_public(
    nvr: dict,
    counts: dict[str, int],
    all_cameras: list[dict] | None = None,
) -> NvrPublic:
    """Không bao giờ trả mật khẩu ra API.

    all_cameras: truyền vào để KHỎI quét lại bảng camera cho từng đầu ghi —
    danh sách NVR gọi hàm này một lần mỗi NVR, để nó tự đọc thì số lần quét
    toàn bảng nhân lên theo số đầu ghi.
    """
    cameras = (
        [cam for cam in all_cameras if cam.get("nvr_id") == nvr["id"]]
        if all_cameras is not None
        else _nvr_cameras(nvr["id"])
    )
    streaming = sum(
        1
        for cam in cameras
        if workers.get(cam["id"]) is not None
        and workers[cam["id"]].status().get("stream_connected")
    )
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
        cameras_streaming=streaming,
        cameras_enabled=sum(1 for cam in cameras if cam.get("enabled", 1)),
        status_detail=NVR_STATUS_DETAIL.get(nvr["id"]),
    )


@app.get("/api/nvrs", response_model=list[NvrPublic])
def list_nvrs() -> list[NvrPublic]:
    counts = database.count_cameras_by_nvr()
    all_cameras = database.list_cameras()
    return [
        nvr_to_public(n, counts, all_cameras)
        for n in database.list_nvrs()
    ]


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


# Sửa những trường này là URL RTSP đã đăng ký trong go2rtc thành SAI.
_CONNECTION_FIELDS = frozenset({"vendor", "host", "rtsp_port", "username", "password"})


@app.put("/api/nvrs/{nvr_id}", response_model=NvrPublic)
async def update_nvr(nvr_id: str, data: NvrUpdate) -> NvrPublic:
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

    # URL RTSP kèm tài khoản/mật khẩu được nhúng thẳng vào cấu hình go2rtc lúc
    # thêm camera. Trước đây sửa mật khẩu chỉ ghi vào cơ sở dữ liệu, go2rtc vẫn
    # dùng mật khẩu cũ nên MỌI camera của đầu ghi chết lặng, không báo lỗi gì,
    # và cách duy nhất để cứu là xoá đi thêm lại từng cái.
    if _CONNECTION_FIELDS & changes.keys():
        try:
            report = await repair_nvr_streams(NvrRecord(**updated))
            LOGGER.info(
                "Đăng ký lại %s luồng cho NVR %s sau khi đổi kết nối",
                report["streams_reregistered"],
                nvr_id,
            )
        except Exception:
            LOGGER.exception("Không đăng ký lại được luồng cho NVR %s", nvr_id)

    return nvr_to_public(updated, database.count_cameras_by_nvr())


async def _diagnose_nvr(nvr: NvrRecord) -> tuple[str, str]:
    """Chẩn đoán đầu ghi theo hai bước, trả về (trạng thái, lý do đọc được).

    Chỉ mở TCP là chưa đủ: đầu ghi vẫn nghe cổng RTSP khi mật khẩu sai hay khi
    hết slot kết nối, nên trạng thái "trực tuyến" cũ vẫn xanh trong lúc toàn bộ
    camera đang chết. Bước hai hỏi DESCRIBE thật bằng tài khoản đang lưu.
    """
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(nvr.host, nvr.rtsp_port), timeout=4.0
        )
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
    except Exception:
        return "offline", f"Không mở được cổng RTSP {nvr.rtsp_port} tới {nvr.host}."

    cameras = _nvr_cameras(nvr.id)
    channel = next(
        (int(cam["channel"]) for cam in cameras if cam.get("channel")), 1
    )
    try:
        result = await check_nvr_credentials(nvr, channel)
    except Exception as exc:
        return "unknown", f"Không kiểm tra được luồng: {type(exc).__name__}"

    if result == "online":
        return "online", f"Cổng RTSP mở, kênh {channel} trả về hình."
    if result == "unauthorized":
        return "unauthorized", (
            f"Cổng RTSP mở nhưng đầu ghi từ chối tài khoản "
            f'"{nvr.username}". Sửa lại mật khẩu rồi bấm Sửa chữa.'
        )
    if result == "offline":
        return "offline", (
            f"Cổng RTSP mở nhưng kênh {channel} không trả về hình — "
            "kênh có thể đã bị xoá hoặc đầu ghi hết slot kết nối."
        )
    return "unknown", "Đầu ghi trả lời nhưng không đọc được kết quả."


@app.post("/api/nvrs/{nvr_id}/probe")
async def probe_nvr(nvr_id: str) -> dict:
    """Kiểm tra đầu ghi: mở cổng RTSP rồi hỏi DESCRIBE thật bằng tài khoản."""
    nvr_dict = database.get_nvr(nvr_id)
    if not nvr_dict:
        raise HTTPException(status_code=404, detail="NVR not found")
    nvr = NvrRecord(**nvr_dict)

    status, detail = await _diagnose_nvr(nvr)
    database.update_nvr_status(nvr_id, status)
    NVR_STATUS_DETAIL[nvr_id] = detail
    return {
        "id": nvr_id,
        "status": status,
        "detail": detail,
        "rtsp_port": nvr.rtsp_port,
    }


@app.post("/api/nvrs/{nvr_id}/repair")
async def repair_nvr(nvr_id: str) -> dict:
    """Sửa chữa đầu ghi: đăng ký lại luồng, dọn luồng mồ côi, bật lại worker."""
    nvr_dict = database.get_nvr(nvr_id)
    if not nvr_dict:
        raise HTTPException(status_code=404, detail="NVR not found")
    nvr = NvrRecord(**nvr_dict)

    status, detail = await _diagnose_nvr(nvr)
    database.update_nvr_status(nvr_id, status)
    NVR_STATUS_DETAIL[nvr_id] = detail
    if status == "unauthorized":
        # Đăng ký lại bằng mật khẩu sai chỉ tổ làm đầu ghi khoá tài khoản.
        return {
            "status": "blocked",
            "nvr_status": status,
            "detail": detail,
            "report": None,
        }

    report = await repair_nvr_streams(nvr)
    return {
        "status": "ok",
        "nvr_status": status,
        "detail": detail,
        "report": report,
    }


@app.get("/api/cameras/{camera_id}/snapshot", include_in_schema=False)
async def camera_snapshot(camera_id: str, width: int = Query(default=320, ge=80, le=1920)) -> Response:
    """Ảnh tĩnh mới nhất của camera, lấy qua go2rtc.

    LUÔN truyền width: ảnh gốc 2560x1440 nặng ~280KB và mất ~5s, còn bản 320px
    chỉ ~12KB trong ~2s — chênh lệch đó quyết định việc bảng quản lý có dùng
    được hay không khi hiện hàng chục ảnh cùng lúc.
    """
    if not database.get_camera(camera_id):
        raise HTTPException(status_code=404, detail="Camera not found")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=3.0)) as client:
            upstream = await client.get(
                f"{settings.go2rtc_url}/api/frame.jpeg",
                params={"src": camera_id, "width": width},
            )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="go2rtc không phản hồi") from exc
    if not upstream.is_success or not upstream.content:
        raise HTTPException(status_code=503, detail="Camera chưa có hình")
    return Response(
        content=upstream.content,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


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
    for d_str in (date_from, date_to):
        if d_str:
            try:
                datetime.fromisoformat(d_str.replace("Z", "+00:00"))
            except ValueError:
                raise HTTPException(status_code=422, detail=f"Invalid ISO 8601 date format: {d_str}")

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


def _asset_version(*names: str) -> str:
    """Vân tay theo thời điểm sửa của tài nguyên để phá cache trình duyệt."""
    stamps = []
    for name in names:
        try:
            stamps.append(int((STATIC_DIR / name).stat().st_mtime))
        except OSError:
            stamps.append(0)
    return str(max(stamps))


def _serve_page(html_name: str, css_name: str, js_name: str) -> Response:
    """Gắn ?v=<mtime> vào CSS/JS của trang.

    Nếu không có, trình duyệt vẫn dùng JS/CSS cũ sau khi cập nhật, dẫn tới
    giao diện mới nhưng mã cũ -> màn hình trống.
    """
    version = _asset_version(css_name, js_name)
    html = (STATIC_DIR / html_name).read_text(encoding="utf-8")
    html = html.replace(f'href="/{css_name}"', f'href="/{css_name}?v={version}"')
    html = html.replace(f'src="/{js_name}"', f'src="/{js_name}?v={version}"')
    return Response(
        content=html,
        media_type="text/html; charset=utf-8",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/", include_in_schema=False)
def serve_index() -> Response:
    return _serve_page("index.html", "styles.css", "app.js")


@app.get("/wall", include_in_schema=False)
def serve_wall() -> Response:
    """Tường video cho màn hình lớn phòng trực."""
    return _serve_page("wall.html", "wall.css", "wall.js")


@app.get("/nvr", include_in_schema=False)
def serve_nvr() -> Response:
    """Trang quản lý đầu ghi NVR và camera."""
    return _serve_page("nvr.html", "styles.css", "nvr.js")


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
