from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager

import sentry_sdk
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from sqlalchemy import select
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .config import settings
from .database import SessionLocal
from .models import User
from .realtime import event_hub
from .routers import auth, core, events, ingest, settings as settings_router
from .security import decode_access_token
from .seed import seed_database


LOGGER = logging.getLogger("camai.api")
REQUESTS = Counter("camai_http_requests_total", "HTTP requests", ["method", "path", "status"])
LATENCY = Histogram("camai_http_request_seconds", "HTTP request latency", ["method", "path"])




async def register_cameras_loop():
    from .models import Camera, Nvr
    from .playback import nvr_live_source, register_go2rtc_stream
    from sqlalchemy import select
    while True:
        try:
            async with SessionLocal() as session:
                cameras = (await session.scalars(select(Camera).where(Camera.enabled.is_(True)))).all()
                all_success = True
                for camera in cameras:
                    nvr = await session.get(Nvr, camera.nvr_id) if camera.nvr_id else None
                    if nvr:
                        quality = camera.settings.get("quality", "high") if camera.settings else "high"
                        subtype = 0 if quality == "high" else 1
                        try:
                            source = nvr_live_source(nvr, camera.channel, subtype=subtype)
                            await register_go2rtc_stream(camera.stream_key, source)
                        except Exception as e:
                            LOGGER.error(f"Failed to register camera {camera.stream_key} to go2rtc: {e}")
                            all_success = False
                if all_success and cameras:
                    LOGGER.info("Successfully registered all cameras to go2rtc")
                    break
        except Exception as e:
            LOGGER.error(f"Global error in register_cameras_loop: {e}")
        await asyncio.sleep(5)

async def camera_status_prober():

    while True:
        try:
            async with SessionLocal() as session:
                from .models import Nvr, Camera
                from .nvr_discovery import probe_nvr_cameras
                nvrs = (await session.scalars(select(Nvr))).all()
                for nvr in nvrs:
                    # Skip probing if NVR itself is offline
                    if nvr.status == "offline":
                        continue
                    
                    cameras = (await session.scalars(select(Camera).where(Camera.nvr_id == nvr.id))).all()
                    if not cameras:
                        continue
                        
                    channels = [c.channel for c in cameras]
                    try:
                        status_map = await probe_nvr_cameras(nvr, channels)
                        for camera in cameras:
                            if camera.channel in status_map and camera.status != status_map[camera.channel]:
                                camera.status = status_map[camera.channel]
                        await session.commit()
                    except Exception as e:
                        LOGGER.error(f"Background probe error for NVR {nvr.name}: {e}")
        except asyncio.CancelledError:
            break
        except Exception as e:
            LOGGER.error(f"Global background prober error: {e}")
            
        await asyncio.sleep(60)

@asynccontextmanager
async def lifespan(_: FastAPI):
    async with SessionLocal() as session:
        await seed_database(session)
        # Register all cameras to go2rtc
        from .models import Camera, Nvr
        from .playback import nvr_live_source, register_go2rtc_stream
        cameras = (await session.scalars(select(Camera))).all()
        for camera in cameras:
            nvr = await session.get(Nvr, camera.nvr_id) if camera.nvr_id else None
            if nvr:
                quality = camera.settings.get("quality", "high") if camera.settings else "high"
                subtype = 0 if quality == "high" else 1
                try:
                    source = nvr_live_source(nvr, camera.channel, subtype=subtype)
                    await register_go2rtc_stream(camera.stream_key, source)
                except Exception as e:
                    LOGGER.error(f"Failed to register camera {camera.stream_key} to go2rtc: {e}")
    prober_task = asyncio.create_task(camera_status_prober())
    register_task = asyncio.create_task(register_cameras_loop())
    yield
    prober_task.cancel()
    register_task.cancel()
    try:
        await prober_task
    except asyncio.CancelledError:
        pass


if settings.sentry_dsn:
    sentry_sdk.init(dsn=settings.sentry_dsn, traces_sample_rate=0.1, send_default_pii=False)

docs_enabled = not settings.is_production
app = FastAPI(
    title="CamAI V2 API",
    version="2.0.0",
    docs_url="/api/docs" if docs_enabled else None,
    redoc_url=None,
    openapi_url="/api/openapi.json" if docs_enabled else None,
    lifespan=lifespan,
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
if settings.allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "Authorization", "X-Request-ID"],
    )


@app.middleware("http")
async def request_context(request: Request, call_next):
    trace_id = request.headers.get("x-request-id", "")[:64] or uuid.uuid4().hex
    request.state.trace_id = trace_id
    path = request.url.path
    with LATENCY.labels(request.method, path).time():
        try:
            response = await call_next(request)
        except Exception:
            LOGGER.exception("Unhandled API exception", extra={"trace_id": trace_id, "path": path})
            response = JSONResponse(status_code=500, content={"detail": "Lỗi máy chủ", "trace_id": trace_id})
    response.headers["X-Request-ID"] = trace_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(self)"
    response.headers["Cache-Control"] = "no-store" if path.startswith("/api/v1/auth") else response.headers.get("Cache-Control", "no-cache")
    REQUESTS.labels(request.method, path, response.status_code).inc()
    return response


app.include_router(auth.router, prefix="/api/v1")
app.include_router(core.router, prefix="/api/v1")
app.include_router(events.router, prefix="/api/v1")
app.include_router(ingest.router, prefix="/api/v1")
app.include_router(settings_router.router, prefix="/api/v1")


@app.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.websocket("/api/v1/ws/events")
async def event_socket(websocket: WebSocket) -> None:
    origin = websocket.headers.get("origin")
    if origin and origin not in settings.allowed_origins:
        await websocket.close(code=1008)
        return
    token = websocket.cookies.get("camai_access")
    if not token:
        await websocket.close(code=1008)
        return
    try:
        user_id = decode_access_token(token)
        async with SessionLocal() as session:
            if await session.scalar(select(User.id).where(User.id == user_id, User.is_active.is_(True))) is None:
                await websocket.close(code=1008)
                return
    except Exception:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    try:
        async for queue in event_hub.subscribe():
            while True:
                try:
                    message = await asyncio.wait_for(queue.get(), timeout=20)
                    await websocket.send_json(message)
                except TimeoutError:
                    await websocket.send_json({"type": "ping"})
    except WebSocketDisconnect:
        pass
