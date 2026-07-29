from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, Column, DateTime, Float, ForeignKey, Index, Integer, LargeBinary, String, Table, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class UUIDMixin:
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


user_roles = Table(
    "user_roles",
    Base.metadata,
    Column("user_id", ForeignKey("user.id", ondelete="CASCADE"), primary_key=True),
    Column("role_id", ForeignKey("role.id", ondelete="CASCADE"), primary_key=True),
)

role_permissions = Table(
    "role_permissions",
    Base.metadata,
    Column("role_id", ForeignKey("role.id", ondelete="CASCADE"), primary_key=True),
    Column("permission_id", ForeignKey("permission.id", ondelete="CASCADE"), primary_key=True),
)


class User(UUIDMixin, Base):
    __tablename__ = "user"
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(160))
    password_hash: Mapped[str] = mapped_column(String(512))
    department: Mapped[str] = mapped_column(String(160), default="Vận hành")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    two_factor_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    roles: Mapped[list[Role]] = relationship(secondary=user_roles, back_populates="users", lazy="selectin")


class Role(UUIDMixin, Base):
    __tablename__ = "role"
    name: Mapped[str] = mapped_column(String(80), unique=True)
    description: Mapped[str] = mapped_column(String(255), default="")
    users: Mapped[list[User]] = relationship(secondary=user_roles, back_populates="roles")
    permissions: Mapped[list[Permission]] = relationship(secondary=role_permissions, back_populates="roles", lazy="selectin")


class Permission(UUIDMixin, Base):
    __tablename__ = "permission"
    code: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    description: Mapped[str] = mapped_column(String(255), default="")
    roles: Mapped[list[Role]] = relationship(secondary=role_permissions, back_populates="permissions")


class RefreshSession(UUIDMixin, Base):
    __tablename__ = "refresh_session"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    user_agent: Mapped[str] = mapped_column(String(255), default="")
    ip_address: Mapped[str] = mapped_column(String(64), default="")


class Nvr(UUIDMixin, Base):
    __tablename__ = "nvr"
    name: Mapped[str] = mapped_column(String(160))
    vendor: Mapped[str] = mapped_column(String(40), default="dahua")
    host: Mapped[str] = mapped_column(String(255), index=True)
    http_port: Mapped[int] = mapped_column(Integer, default=80)
    tcp_port: Mapped[int] = mapped_column(Integer, default=37777)
    rtsp_port: Mapped[int] = mapped_column(Integer, default=554)
    username_encrypted: Mapped[bytes] = mapped_column(LargeBinary)
    password_encrypted: Mapped[bytes] = mapped_column(LargeBinary)
    status: Mapped[str] = mapped_column(String(24), default="unknown", index=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    capabilities: Mapped[dict] = mapped_column(JSON, default=dict)
    cameras: Mapped[list[Camera]] = relationship(back_populates="nvr", cascade="all, delete-orphan")
    __table_args__ = (UniqueConstraint("host", "rtsp_port", name="uq_nvr_host_rtsp"),)


class Camera(UUIDMixin, Base):
    __tablename__ = "camera"
    nvr_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("nvr.id", ondelete="SET NULL"), index=True)
    name: Mapped[str] = mapped_column(String(160), index=True)
    location: Mapped[str] = mapped_column(String(255), default="")
    channel: Mapped[int] = mapped_column(Integer, default=1)
    source_type: Mapped[str] = mapped_column(String(32), default="nvr")
    stream_key: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(24), default="unknown", index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    ai_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    fps: Mapped[float] = mapped_column(Float, default=0)
    ai_fps: Mapped[float] = mapped_column(Float, default=0)
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    roi: Mapped[dict] = mapped_column(JSON, default=dict)
    calibration: Mapped[dict] = mapped_column(JSON, default=dict)
    settings: Mapped[dict] = mapped_column(JSON, default=dict)
    nvr: Mapped[Nvr | None] = relationship(back_populates="cameras")
    streams: Mapped[list[Stream]] = relationship(back_populates="camera", cascade="all, delete-orphan")
    __table_args__ = (UniqueConstraint("nvr_id", "channel", name="uq_camera_nvr_channel"),)


class Stream(UUIDMixin, Base):
    __tablename__ = "stream"
    camera_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("camera.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(24), default="live")
    go2rtc_name: Mapped[str] = mapped_column(String(120), unique=True)
    source_uri_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    codec: Mapped[str] = mapped_column(String(24), default="unknown")
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)
    fps: Mapped[float] = mapped_column(Float, default=0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    camera: Mapped[Camera] = relationship(back_populates="streams")


class Plate(UUIDMixin, Base):
    __tablename__ = "plate"
    normalized_text: Mapped[str] = mapped_column(String(20), index=True)
    raw_text: Mapped[str] = mapped_column(String(40), default="")
    plate_type: Mapped[str] = mapped_column(String(32), default="unknown", index=True)
    plate_color: Mapped[str] = mapped_column(String(24), default="unknown")
    province_code: Mapped[str] = mapped_column(String(4), default="", index=True)
    province_name: Mapped[str] = mapped_column(String(64), default="")
    confidence: Mapped[float] = mapped_column(Float, default=0)
    ocr_score: Mapped[float] = mapped_column(Float, default=0)
    __table_args__ = (Index("ix_plate_text_created", "normalized_text", "created_at"),)


class Vehicle(UUIDMixin, Base):
    __tablename__ = "vehicle"
    vehicle_type: Mapped[str] = mapped_column(String(32), index=True)
    color: Mapped[str] = mapped_column(String(32), default="unknown", index=True)
    make: Mapped[str] = mapped_column(String(80), default="")
    model: Mapped[str] = mapped_column(String(80), default="")
    identity_name: Mapped[str] = mapped_column(String(160), default="", index=True)
    watchlist: Mapped[str] = mapped_column(String(32), default="none", index=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    embedding: Mapped[list | None] = mapped_column(JSON)


class Snapshot(UUIDMixin, Base):
    __tablename__ = "snapshot"
    storage_key: Mapped[str] = mapped_column(String(512), unique=True)
    kind: Mapped[str] = mapped_column(String(24), default="scene")
    mime_type: Mapped[str] = mapped_column(String(80), default="image/jpeg")
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)


class Playback(UUIDMixin, Base):
    __tablename__ = "playback"
    nvr_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("nvr.id", ondelete="SET NULL"), index=True)
    camera_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("camera.id", ondelete="CASCADE"), index=True)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    provider_reference: Mapped[str] = mapped_column(String(512), default="")
    go2rtc_name: Mapped[str] = mapped_column(String(160), default="")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Event(UUIDMixin, Base):
    __tablename__ = "event"
    camera_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("camera.id", ondelete="CASCADE"), index=True)
    vehicle_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("vehicle.id", ondelete="SET NULL"), index=True)
    plate_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("plate.id", ondelete="SET NULL"), index=True)
    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("snapshot.id", ondelete="SET NULL"))
    plate_snapshot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("snapshot.id", ondelete="SET NULL"))
    playback_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("playback.id", ondelete="SET NULL"))
    event_type: Mapped[str] = mapped_column(String(48), index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    track_id: Mapped[str] = mapped_column(String(80), default="", index=True)
    direction: Mapped[str] = mapped_column(String(32), default="unknown")
    lane: Mapped[str] = mapped_column(String(32), default="")
    speed_kph: Mapped[float | None] = mapped_column(Float)
    confidence: Mapped[float] = mapped_column(Float, default=0)
    bbox: Mapped[list] = mapped_column(JSON, default=list)
    trajectory: Mapped[list] = mapped_column(JSON, default=list)
    attributes: Mapped[dict] = mapped_column(JSON, default=dict)
    camera: Mapped[Camera] = relationship()
    vehicle: Mapped[Vehicle | None] = relationship()
    plate: Mapped[Plate | None] = relationship()
    snapshot: Mapped[Snapshot | None] = relationship(foreign_keys=[snapshot_id])
    plate_snapshot: Mapped[Snapshot | None] = relationship(foreign_keys=[plate_snapshot_id])
    playback: Mapped[Playback | None] = relationship()
    __table_args__ = (
        Index("ix_event_camera_time", "camera_id", "occurred_at"),
        Index("ix_event_type_time", "event_type", "occurred_at"),
    )


class WatchlistEntry(UUIDMixin, Base):
    __tablename__ = "watchlist_entry"
    plate_pattern: Mapped[str] = mapped_column(String(40), index=True)
    category: Mapped[str] = mapped_column(String(32), index=True)
    label: Mapped[str] = mapped_column(String(160))
    severity: Mapped[str] = mapped_column(String(16), default="medium")
    notes: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class AuditLog(UUIDMixin, Base):
    __tablename__ = "audit_log"
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"), index=True)
    action: Mapped[str] = mapped_column(String(120), index=True)
    resource_type: Mapped[str] = mapped_column(String(80), index=True)
    resource_id: Mapped[str] = mapped_column(String(80), default="")
    ip_address: Mapped[str] = mapped_column(String(64), default="")
    trace_id: Mapped[str] = mapped_column(String(64), index=True)
    details: Mapped[dict] = mapped_column(JSON, default=dict)


class Setting(UUIDMixin, Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(160), unique=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    is_secret: Mapped[bool] = mapped_column(Boolean, default=False)


class AIModel(UUIDMixin, Base):
    __tablename__ = "ai_model"
    name: Mapped[str] = mapped_column(String(160), unique=True)
    task: Mapped[str] = mapped_column(String(48), index=True)
    family: Mapped[str] = mapped_column(String(48), default="ultralytics")
    version: Mapped[str] = mapped_column(String(80), default="")
    artifact_path: Mapped[str] = mapped_column(String(512), default="")
    runtime: Mapped[str] = mapped_column(String(32), default="pytorch")
    device: Mapped[str] = mapped_column(String(32), default="cpu")
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
