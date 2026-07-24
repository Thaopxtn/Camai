from __future__ import annotations

import asyncio
import os
import platform
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, time, timezone
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import write_audit
from ..database import get_session
from ..models import AIModel, Camera, Event, Nvr, Plate, Stream, User, Vehicle
from ..nvr_discovery import discover_channels
from ..playback import nvr_live_source, register_go2rtc_stream
from ..schemas import AIModelPublic, CameraCreate, CameraPublic, NvrCreate, NvrPublic, OverviewPublic
from ..security import encrypt_secret, get_current_user, require_permissions, verify_csrf


router = APIRouter(tags=["platform"])


@router.get("/health")
async def health() -> dict:
    return {"status": "ok", "service": "camai-api", "version": "2.0.0"}


@router.get("/overview", response_model=OverviewPublic)
async def overview(
    _: Annotated[User, Depends(require_permissions("live:view"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> OverviewPublic:
    start = datetime.combine(datetime.now(timezone.utc).date(), time.min, tzinfo=timezone.utc)
    total = await session.scalar(select(func.count()).select_from(Camera)) or 0
    online = await session.scalar(select(func.count()).select_from(Camera).where(Camera.status == "online")) or 0
    events_today = await session.scalar(select(func.count()).select_from(Event).where(Event.occurred_at >= start)) or 0
    plates_today = await session.scalar(select(func.count()).select_from(Event).join(Plate, Event.plate_id == Plate.id).where(Event.occurred_at >= start)) or 0
    hits = await session.scalar(select(func.count()).select_from(Event).join(Vehicle, Event.vehicle_id == Vehicle.id).where(Event.occurred_at >= start, Vehicle.watchlist != "none")) or 0
    ai_fps = await session.scalar(select(func.coalesce(func.sum(Camera.ai_fps), 0.0))) or 0
    return OverviewPublic(
        cameras_total=total,
        cameras_online=online,
        cameras_offline=max(0, total - online),
        events_today=events_today,
        plates_today=plates_today,
        watchlist_hits_today=hits,
        ai_fps=float(ai_fps),
        system={"hostname": platform.node(), "os": platform.system(), "cpu_count": os.cpu_count() or 0},
    )


@router.get("/nvrs", response_model=list[NvrPublic])
async def list_nvrs(
    _: Annotated[User, Depends(require_permissions("infrastructure:manage"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[NvrPublic]:
    rows = (await session.execute(
        select(Nvr, func.count(Camera.id)).outerjoin(Camera).group_by(Nvr.id).order_by(Nvr.name)
    )).all()
    return [NvrPublic.model_validate({
        "id": nvr.id, "name": nvr.name, "vendor": nvr.vendor, "host": nvr.host,
        "http_port": nvr.http_port, "tcp_port": nvr.tcp_port, "rtsp_port": nvr.rtsp_port,
        "status": nvr.status, "last_seen_at": nvr.last_seen_at, "camera_count": count,
    }) for nvr, count in rows]


@router.post("/nvrs", response_model=NvrPublic, status_code=201, dependencies=[Depends(verify_csrf)])
async def create_nvr(
    payload: NvrCreate,
    request: Request,
    user: Annotated[User, Depends(require_permissions("infrastructure:manage"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> NvrPublic:
    existing = await session.scalar(select(Nvr).where(Nvr.host == payload.host, Nvr.rtsp_port == payload.rtsp_port))
    if existing:
        raise HTTPException(status_code=409, detail="NVR đã tồn tại")
    nvr = Nvr(
        name=payload.name, vendor=payload.vendor, host=payload.host,
        http_port=payload.http_port, tcp_port=payload.tcp_port, rtsp_port=payload.rtsp_port,
        username_encrypted=encrypt_secret(payload.username), password_encrypted=encrypt_secret(payload.password),
    )
    session.add(nvr)
    await session.flush()
    await write_audit(session, request, user, "nvr.create", "nvr", str(nvr.id), {"host": nvr.host, "vendor": nvr.vendor})
    await session.commit()
    return NvrPublic(
        id=nvr.id,
        name=nvr.name,
        vendor=nvr.vendor,
        host=nvr.host,
        http_port=nvr.http_port,
        tcp_port=nvr.tcp_port,
        rtsp_port=nvr.rtsp_port,
        status=nvr.status,
        last_seen_at=nvr.last_seen_at,
        camera_count=0,
    )


@router.post("/nvrs/{nvr_id}/probe", dependencies=[Depends(verify_csrf)])
async def probe_nvr(
    nvr_id: uuid.UUID,
    request: Request,
    user: Annotated[User, Depends(require_permissions("infrastructure:manage"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict:
    nvr = await session.get(Nvr, nvr_id)
    if nvr is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy NVR")
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(nvr.host, nvr.rtsp_port), timeout=3)
        writer.close()
        await writer.wait_closed()
        nvr.status = "online"
        nvr.last_seen_at = datetime.now(timezone.utc)
    except (OSError, TimeoutError):
        nvr.status = "offline"
    await write_audit(session, request, user, "nvr.probe", "nvr", str(nvr.id), {"status": nvr.status})
    await session.commit()
    return {"id": nvr.id, "status": nvr.status, "rtsp_port": nvr.rtsp_port}


@router.post("/nvrs/{nvr_id}/discover", dependencies=[Depends(verify_csrf)])
async def discover_nvr_channels(
    nvr_id: uuid.UUID,
    request: Request,
    user: Annotated[User, Depends(require_permissions("infrastructure:manage"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict:
    nvr = await session.get(Nvr, nvr_id)
    if nvr is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy NVR")
    try:
        channels = await discover_channels(nvr)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (httpx.HTTPError, ET.ParseError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="Không thể đọc danh sách kênh từ NVR") from exc
    await write_audit(session, request, user, "nvr.discover", "nvr", str(nvr.id), {"channel_count": len(channels)})
    await session.commit()
    return {"nvr_id": nvr.id, "vendor": nvr.vendor, "channels": channels}


def camera_public(camera: Camera) -> CameraPublic:
    return CameraPublic(
        id=camera.id, nvr_id=camera.nvr_id, name=camera.name, location=camera.location,
        channel=camera.channel, source_type=camera.source_type, stream_key=camera.stream_key,
        status=camera.status, enabled=camera.enabled, ai_enabled=camera.ai_enabled,
        fps=camera.fps, ai_fps=camera.ai_fps, latitude=camera.latitude, longitude=camera.longitude,
        live_url=f"/go2rtc/stream.html?src={camera.stream_key}&mode=webrtc,mse,hls&background=true",
    )


@router.get("/cameras", response_model=list[CameraPublic])
async def list_cameras(
    _: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[CameraPublic]:
    cameras = (await session.scalars(select(Camera).order_by(Camera.name))).all()
    return [camera_public(camera) for camera in cameras]


@router.post("/cameras", response_model=CameraPublic, status_code=201, dependencies=[Depends(verify_csrf)])
async def create_camera(
    payload: CameraCreate,
    request: Request,
    user: Annotated[User, Depends(require_permissions("infrastructure:manage"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> CameraPublic:
    nvr = await session.get(Nvr, payload.nvr_id) if payload.nvr_id else None
    if payload.nvr_id and nvr is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy NVR")
    duplicate = await session.scalar(select(Camera.id).where(
        (Camera.stream_key == payload.stream_key)
        | ((Camera.nvr_id == payload.nvr_id) & (Camera.channel == payload.channel))
    ))
    if duplicate:
        raise HTTPException(status_code=409, detail="Camera hoặc khóa luồng đã tồn tại")
    source = None
    if nvr:
        try:
            source = nvr_live_source(nvr, payload.channel)
            await register_go2rtc_stream(payload.stream_key, source)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except httpx.HTTPError as exc:
            raise HTTPException(status_code=502, detail="Không thể đăng ký luồng camera trên go2rtc") from exc
    camera = Camera(**payload.model_dump(), status="unknown")
    session.add(camera)
    await session.flush()
    if source:
        session.add(Stream(
            camera_id=camera.id,
            kind="live",
            go2rtc_name=camera.stream_key,
            source_uri_encrypted=encrypt_secret(source),
            enabled=True,
        ))
    await write_audit(session, request, user, "camera.create", "camera", str(camera.id))
    await session.commit()
    return camera_public(camera)


@router.get("/ai-models", response_model=list[AIModelPublic])
async def list_ai_models(
    _: Annotated[User, Depends(require_permissions("ai:manage"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[AIModelPublic]:
    return list((await session.scalars(select(AIModel).order_by(AIModel.task, AIModel.name))).all())
