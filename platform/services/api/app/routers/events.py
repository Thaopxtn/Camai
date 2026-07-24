from __future__ import annotations

import fnmatch
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..audit import write_audit
from ..config import settings
from ..database import get_session
from ..models import Camera, Event, Nvr, Snapshot, User, WatchlistEntry
from ..playback import nvr_playback_source, register_go2rtc_stream
from ..schemas import EventPublic, PaginatedEvents, PlaybackSessionPublic, WatchlistCreate, WatchlistPublic
from ..security import require_permissions, verify_csrf


router = APIRouter(tags=["events"])


def event_public(event: Event) -> EventPublic:
    return EventPublic(
        id=event.id,
        occurred_at=event.occurred_at,
        ended_at=event.ended_at,
        event_type=event.event_type,
        track_id=event.track_id,
        confidence=event.confidence,
        direction=event.direction,
        lane=event.lane,
        speed_kph=event.speed_kph,
        camera_id=event.camera_id,
        camera_name=event.camera.name,
        camera_location=event.camera.location,
        vehicle_type=event.vehicle.vehicle_type if event.vehicle else "unknown",
        vehicle_color=event.vehicle.color if event.vehicle else "unknown",
        identity_name=event.vehicle.identity_name if event.vehicle else "",
        watchlist=event.vehicle.watchlist if event.vehicle else "none",
        plate_text=event.plate.normalized_text if event.plate else "",
        raw_plate_text=event.plate.raw_text if event.plate else "",
        plate_type=event.plate.plate_type if event.plate else "unknown",
        plate_color=event.plate.plate_color if event.plate else "unknown",
        ocr_score=event.plate.ocr_score if event.plate else 0,
        snapshot_url=f"/api/v1/snapshots/{event.snapshot_id}" if event.snapshot_id else None,
        plate_snapshot_url=f"/api/v1/snapshots/{event.plate_snapshot_id}" if event.plate_snapshot_id else None,
        playback_url=f"/playback?event={event.id}" if event.playback_id else None,
    )


@router.get("/events", response_model=PaginatedEvents)
async def search_events(
    _: Annotated[User, Depends(require_permissions("events:view"))],
    session: Annotated[AsyncSession, Depends(get_session)],
    plate: str = Query(default="", max_length=20),
    camera_id: uuid.UUID | None = None,
    event_type: str = Query(default="", max_length=48),
    vehicle_type: str = Query(default="", max_length=32),
    vehicle_color: str = Query(default="", max_length=32),
    watchlist: str = Query(default="", max_length=32),
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    limit: int = Query(default=48, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> PaginatedEvents:
    from ..models import Plate, Vehicle

    filters = []
    normalized_plate = "".join(ch for ch in plate.upper() if ch.isalnum())
    if normalized_plate:
        filters.append(Plate.normalized_text.contains(normalized_plate))
    if camera_id:
        filters.append(Event.camera_id == camera_id)
    if event_type:
        filters.append(Event.event_type == event_type)
    if vehicle_type:
        filters.append(Vehicle.vehicle_type == vehicle_type)
    if vehicle_color:
        filters.append(Vehicle.color == vehicle_color)
    if watchlist:
        filters.append(Vehicle.watchlist == watchlist)
    if date_from:
        filters.append(Event.occurred_at >= date_from)
    if date_to:
        filters.append(Event.occurred_at <= date_to)

    base = select(Event).outerjoin(Plate, Event.plate_id == Plate.id).outerjoin(Vehicle, Event.vehicle_id == Vehicle.id).where(*filters)
    total = await session.scalar(select(func.count()).select_from(base.subquery())) or 0
    query = base.options(
        selectinload(Event.camera), selectinload(Event.vehicle), selectinload(Event.plate),
    ).order_by(Event.occurred_at.desc()).limit(limit).offset(offset)
    items = (await session.scalars(query)).unique().all()
    return PaginatedEvents(total=total, limit=limit, offset=offset, items=[event_public(item) for item in items])


@router.get("/watchlists", response_model=list[WatchlistPublic])
async def list_watchlists(
    _: Annotated[User, Depends(require_permissions("events:view"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[WatchlistPublic]:
    return list((await session.scalars(select(WatchlistEntry).order_by(WatchlistEntry.created_at.desc()))).all())


@router.post("/watchlists", response_model=WatchlistPublic, status_code=201, dependencies=[Depends(verify_csrf)])
async def create_watchlist(
    payload: WatchlistCreate,
    request: Request,
    user: Annotated[User, Depends(require_permissions("watchlist:manage"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> WatchlistPublic:
    item = WatchlistEntry(**payload.model_dump())
    session.add(item)
    await session.flush()
    await write_audit(session, request, user, "watchlist.create", "watchlist_entry", str(item.id), {"category": item.category})
    await session.commit()
    return item


@router.get("/snapshots/{snapshot_id}", response_class=FileResponse)
async def get_snapshot(
    snapshot_id: uuid.UUID,
    _: Annotated[User, Depends(require_permissions("events:view"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> FileResponse:
    snapshot = await session.get(Snapshot, snapshot_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy ảnh")
    base = Path(settings.event_data_dir).resolve()
    candidate = (base / snapshot.storage_key).resolve()
    if not candidate.is_relative_to(base) or not candidate.is_file():
        raise HTTPException(status_code=404, detail="Không tìm thấy tệp ảnh")
    return FileResponse(candidate, media_type=snapshot.mime_type, filename=None)


@router.post(
    "/events/{event_id}/playback",
    response_model=PlaybackSessionPublic,
    dependencies=[Depends(verify_csrf)],
)
async def start_event_playback(
    event_id: uuid.UUID,
    request: Request,
    user: Annotated[User, Depends(require_permissions("events:view"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PlaybackSessionPublic:
    event = await session.scalar(
        select(Event)
        .where(Event.id == event_id)
        .options(
            selectinload(Event.playback),
            selectinload(Event.camera).selectinload(Camera.nvr),
        )
    )
    if event is None or event.playback is None:
        raise HTTPException(status_code=404, detail="Sự kiện không có playback")
    nvr: Nvr | None = event.camera.nvr
    if nvr is None:
        raise HTTPException(status_code=422, detail="Camera không gắn với NVR")
    try:
        source = nvr_playback_source(nvr, event.camera, event.playback)
        stream_name = f"playback_{event.id.hex}"
        await register_go2rtc_stream(stream_name, source)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Không thể khởi tạo playback trên go2rtc") from exc

    expires_at = datetime.now(timezone.utc) + timedelta(minutes=30)
    event.playback.go2rtc_name = stream_name
    event.playback.expires_at = expires_at
    await write_audit(session, request, user, "event.playback", "event", str(event.id))
    await session.commit()
    return PlaybackSessionPublic(
        event_id=event.id,
        stream_name=stream_name,
        stream_url=f"/go2rtc/stream.html?src={stream_name}&mode=webrtc,mse,hls&background=true",
        start_at=event.playback.start_at,
        end_at=event.playback.end_at,
        expires_at=expires_at,
    )


async def match_watchlist(session: AsyncSession, plate_text: str) -> WatchlistEntry | None:
    if not plate_text:
        return None
    candidates = (await session.scalars(select(WatchlistEntry).where(WatchlistEntry.is_active.is_(True)))).all()
    return next((item for item in candidates if fnmatch.fnmatchcase(plate_text, item.plate_pattern)), None)
