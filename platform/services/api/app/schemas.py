from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import PurePosixPath
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class LoginRequest(StrictModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=256)


class UserPublic(StrictModel):
    id: uuid.UUID
    email: EmailStr
    display_name: str
    department: str
    roles: list[str]
    permissions: list[str]


class SessionPublic(StrictModel):
    user: UserPublic
    expires_in: int


class NvrCreate(StrictModel):
    name: str = Field(min_length=2, max_length=160)
    vendor: Literal["dahua", "hikvision", "kbvision", "unv", "vantech", "hanwha", "axis", "onvif"]
    host: str = Field(min_length=1, max_length=255, pattern=r"^[A-Za-z0-9._:-]+$")
    http_port: int = Field(default=80, ge=1, le=65535)
    tcp_port: int = Field(default=37777, ge=1, le=65535)
    rtsp_port: int = Field(default=554, ge=1, le=65535)
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class NvrPublic(StrictModel):
    id: uuid.UUID
    name: str
    vendor: str
    host: str
    http_port: int
    tcp_port: int
    rtsp_port: int
    status: str
    last_seen_at: datetime | None
    camera_count: int = 0


class CameraCreate(StrictModel):
    nvr_id: uuid.UUID | None = None
    name: str = Field(min_length=2, max_length=160)
    location: str = Field(default="", max_length=255)
    channel: int = Field(default=1, ge=1, le=512)
    source_type: Literal["nvr", "rtsp", "rtmp", "http", "onvif", "usb"] = "nvr"
    stream_key: str = Field(min_length=1, max_length=120, pattern=r"^[a-zA-Z0-9_-]+$")
    ai_enabled: bool = True
    quality: Literal["high", "sub"] = "high"


class CameraUpdate(StrictModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    location: str | None = Field(default=None, max_length=255)
    ai_enabled: bool | None = None
    quality: Literal["high", "sub"] | None = None


class NvrUpdate(StrictModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    vendor: Literal["dahua", "hikvision", "kbvision", "unv", "vantech", "hanwha", "axis", "onvif"] | None = None
    host: str | None = Field(default=None, min_length=1, max_length=255, pattern=r"^[A-Za-z0-9._:-]+$")
    http_port: int | None = Field(default=None, ge=1, le=65535)
    tcp_port: int | None = Field(default=None, ge=1, le=65535)
    rtsp_port: int | None = Field(default=None, ge=1, le=65535)
    username: str | None = Field(default=None, min_length=1, max_length=128)
    password: str | None = Field(default=None, min_length=1, max_length=256)


class CameraPublic(StrictModel):
    id: uuid.UUID
    nvr_id: uuid.UUID | None
    name: str
    location: str
    channel: int
    source_type: str
    stream_key: str
    status: str
    enabled: bool
    ai_enabled: bool
    fps: float
    ai_fps: float
    latitude: float | None
    longitude: float | None
    live_url: str
    quality: str | None = None


class EventIngest(StrictModel):
    camera_id: uuid.UUID
    event_type: str = Field(min_length=2, max_length=48)
    occurred_at: datetime
    ended_at: datetime | None = None
    track_id: str = Field(default="", max_length=80)
    vehicle_type: str = Field(default="unknown", max_length=32)
    vehicle_color: str = Field(default="unknown", max_length=32)
    plate_text: str = Field(default="", max_length=20)
    raw_plate_text: str = Field(default="", max_length=40)
    plate_type: str = Field(default="unknown", max_length=32)
    plate_color: str = Field(default="unknown", max_length=24)
    detection_confidence: float = Field(default=0, ge=0, le=1)
    ocr_score: float = Field(default=0, ge=0, le=1)
    bbox: list[float] = Field(default_factory=list, max_length=4)
    trajectory: list[list[float]] = Field(default_factory=list, max_length=2048)
    direction: str = Field(default="unknown", max_length=32)
    lane: str = Field(default="", max_length=32)
    speed_kph: float | None = Field(default=None, ge=0, le=400)
    attributes: dict = Field(default_factory=dict)
    playback_start_at: datetime | None = None
    playback_end_at: datetime | None = None
    snapshot_storage_key: str = Field(default="", max_length=512)
    plate_snapshot_storage_key: str = Field(default="", max_length=512)

    @field_validator("plate_text")
    @classmethod
    def normalize_plate(cls, value: str) -> str:
        return "".join(ch for ch in value.upper() if ch.isalnum())

    @field_validator("raw_plate_text")
    @classmethod
    def clean_raw_plate(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("snapshot_storage_key", "plate_snapshot_storage_key")
    @classmethod
    def safe_storage_key(cls, value: str) -> str:
        path = PurePosixPath(value)
        if value and (path.is_absolute() or ".." in path.parts or "\\" in value):
            raise ValueError("snapshot storage key must be a safe relative path")
        return value


class EventPublic(StrictModel):
    id: uuid.UUID
    occurred_at: datetime
    ended_at: datetime | None
    event_type: str
    track_id: str
    confidence: float
    direction: str
    lane: str
    speed_kph: float | None
    camera_id: uuid.UUID
    camera_name: str
    camera_location: str
    vehicle_type: str
    vehicle_color: str
    identity_name: str
    watchlist: str
    plate_text: str
    raw_plate_text: str
    plate_type: str
    plate_color: str
    ocr_score: float
    snapshot_url: str | None
    plate_snapshot_url: str | None
    playback_url: str | None


class PaginatedEvents(StrictModel):
    total: int
    limit: int
    offset: int
    items: list[EventPublic]


class PlaybackSessionPublic(StrictModel):
    event_id: uuid.UUID
    stream_name: str
    stream_url: str
    start_at: datetime
    end_at: datetime
    expires_at: datetime


class WatchlistCreate(StrictModel):
    plate_pattern: str = Field(min_length=2, max_length=40)
    category: Literal["whitelist", "blacklist", "vip", "wanted", "stolen", "banned"]
    label: str = Field(min_length=2, max_length=160)
    severity: Literal["low", "medium", "high", "critical"] = "medium"
    notes: str = Field(default="", max_length=2000)

    @field_validator("plate_pattern")
    @classmethod
    def normalize_pattern(cls, value: str) -> str:
        return "".join(ch for ch in value.upper() if ch.isalnum() or ch in "*?")


class WatchlistPublic(StrictModel):
    id: uuid.UUID
    plate_pattern: str
    category: str
    label: str
    severity: str
    notes: str
    is_active: bool
    created_at: datetime


class AIModelPublic(StrictModel):
    id: uuid.UUID
    name: str
    task: str
    family: str
    version: str
    runtime: str
    device: str
    enabled: bool
    config: dict


class OverviewPublic(StrictModel):
    cameras_total: int
    cameras_online: int
    cameras_offline: int
    events_today: int
    plates_today: int
    watchlist_hits_today: int
    ai_fps: float
    system: dict
