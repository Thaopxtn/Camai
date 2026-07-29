from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..database import get_session
from ..models import Camera, Event, Plate, Playback, Setting, Snapshot, Vehicle
from ..realtime import event_hub
from ..schemas import EventIngest, EventPublic
from .events import event_public, match_watchlist


router = APIRouter(prefix="/ingest", tags=["ai-ingest"], include_in_schema=False)


async def add_snapshot(session: AsyncSession, storage_key: str, kind: str) -> Snapshot | None:
    if not storage_key:
        return None
    base = Path(settings.event_data_dir).resolve()
    path = (base / storage_key).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        raise HTTPException(status_code=422, detail=f"Snapshot {kind} not found")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    snapshot = Snapshot(
        storage_key=storage_key,
        kind=kind,
        mime_type="image/jpeg",
        sha256=digest.hexdigest(),
        size_bytes=path.stat().st_size,
    )
    session.add(snapshot)
    await session.flush()
    return snapshot


def require_ai_token(token: Annotated[str | None, Header(alias="X-CamAI-Token")] = None) -> None:
    if not token or not secrets.compare_digest(token, settings.internal_ai_token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid service token")


@router.get("/cameras", dependencies=[Depends(require_ai_token)])
async def camera_inventory(session: Annotated[AsyncSession, Depends(get_session)]) -> list[dict]:
    from sqlalchemy import select

    cameras = (await session.scalars(select(Camera).where(Camera.enabled.is_(True)).order_by(Camera.name))).all()
    return [{
        "id": str(camera.id),
        "name": camera.name,
        "stream_key": camera.stream_key,
        "enabled": camera.enabled,
        "ai_enabled": camera.ai_enabled,
    } for camera in cameras]


@router.get("/config", dependencies=[Depends(require_ai_token)])
async def get_ai_config(session: Annotated[AsyncSession, Depends(get_session)]) -> dict:
    from sqlalchemy import select
    setting = await session.scalar(select(Setting).where(Setting.key == "ai_config"))
    if not setting or not setting.value:
        return {
            "confidence": 0.35,
            "iou": 0.5,
            "ocr_threshold": 0.62,
            "tracker": "botsort",
            "runtime": "pytorch",
            "device": "cpu",
            "model": "yolo11n.pt",
            "plate_model": "/models/license-plate.onnx",
            "ocr_engine": "paddle"
        }
    return setting.value


@router.post("/events", response_model=EventPublic, status_code=201, dependencies=[Depends(require_ai_token)])
async def ingest_event(payload: EventIngest, session: Annotated[AsyncSession, Depends(get_session)]) -> EventPublic:
    camera = await session.get(Camera, payload.camera_id)
    if camera is None or not camera.enabled:
        raise HTTPException(status_code=404, detail="Camera not found or disabled")

    watchlist = await match_watchlist(session, payload.plate_text)
    vehicle = Vehicle(
        vehicle_type=payload.vehicle_type,
        color=payload.vehicle_color,
        identity_name=watchlist.label if watchlist else "",
        watchlist=watchlist.category if watchlist else "none",
    )
    session.add(vehicle)
    await session.flush()

    plate = None
    if payload.plate_text:
        plate = Plate(
            normalized_text=payload.plate_text,
            raw_text=payload.raw_plate_text,
            plate_type=payload.plate_type,
            plate_color=payload.plate_color,
            province_code=payload.plate_text[:2] if payload.plate_text[:2].isdigit() else "",
            province_name=payload.province_name or "",
            confidence=payload.detection_confidence,
            ocr_score=payload.ocr_score,
        )
        session.add(plate)
        await session.flush()

    playback = None
    if payload.playback_start_at:
        playback = Playback(
            nvr_id=camera.nvr_id,
            camera_id=camera.id,
            start_at=payload.playback_start_at,
            end_at=payload.playback_end_at or payload.playback_start_at + timedelta(seconds=15),
        )
        session.add(playback)
        await session.flush()

    snapshot = await add_snapshot(session, payload.snapshot_storage_key, "scene")
    plate_snapshot = await add_snapshot(session, payload.plate_snapshot_storage_key, "plate")

    event = Event(
        camera_id=camera.id,
        vehicle_id=vehicle.id,
        plate_id=plate.id if plate else None,
        playback_id=playback.id if playback else None,
        snapshot_id=snapshot.id if snapshot else None,
        plate_snapshot_id=plate_snapshot.id if plate_snapshot else None,
        event_type=payload.event_type,
        occurred_at=payload.occurred_at,
        ended_at=payload.ended_at,
        track_id=payload.track_id,
        direction=payload.direction,
        lane=payload.lane,
        speed_kph=payload.speed_kph,
        confidence=payload.detection_confidence,
        bbox=payload.bbox,
        trajectory=payload.trajectory,
        attributes=payload.attributes,
    )
    session.add(event)
    await session.commit()
    await session.refresh(event, attribute_names=["camera", "vehicle", "plate", "playback"])
    public = event_public(event)
    await event_hub.publish({"type": "event.created", "data": public.model_dump(mode="json")})
    return public
