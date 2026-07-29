from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictRequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

class NvrCreate(StrictRequestModel):
    name: str = Field(min_length=1, max_length=100)
    vendor: Literal["dahua", "kbvision", "vantech", "hikvision"]
    host: str = Field(min_length=1, max_length=200)
    http_port: int = Field(default=80, ge=1, le=65535)
    tcp_port: int = Field(default=37777, ge=1, le=65535)
    rtsp_port: int = Field(default=554, ge=1, le=65535)
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=100)

class NvrPublic(BaseModel):
    id: str
    name: str
    vendor: str
    host: str
    http_port: int
    tcp_port: int
    rtsp_port: int
    status: str


class CameraCreate(StrictRequestModel):
    name: str = Field(min_length=1, max_length=100)
    location: str = Field(min_length=1, max_length=200)
    rtsp_url: str = Field(default="", max_length=2_048)
    nvr_id: str | None = None
    channel: int | None = None

    @field_validator("rtsp_url")
    @classmethod
    def validate_rtsp_url(cls, value: str) -> str:
        if not value:
            return value
        parsed = urlsplit(value)
        if parsed.scheme not in {"rtsp", "rtsps"} and not value.startswith("file://"):
            if not parsed.hostname:
                raise ValueError("A valid rtsp:// or rtsps:// URL is required")
        return value


class CameraPublic(BaseModel):
    id: str
    name: str
    location: str
    source_type: Literal["network", "file"]
    source_label: str


def camera_to_public(camera: dict[str, Any]) -> dict[str, Any]:
    rtsp_url = str(camera.get("rtsp_url", ""))
    is_file = rtsp_url.startswith("file://")
    source_label = (
        PurePosixPath(rtsp_url[7:]).name if is_file else "RTSP"
    )
    return CameraPublic(
        id=str(camera["id"]),
        name=str(camera["name"]),
        location=str(camera["location"]),
        source_type="file" if is_file else "network",
        source_label=source_label or "Video",
    ).model_dump()
