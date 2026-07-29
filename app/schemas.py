from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictRequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CameraCreate(StrictRequestModel):
    name: str = Field(min_length=1, max_length=100)
    location: str = Field(min_length=1, max_length=200)
    rtsp_url: str = Field(min_length=8, max_length=2_048)

    @field_validator("rtsp_url")
    @classmethod
    def validate_rtsp_url(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme not in {"rtsp", "rtsps"} or not parsed.hostname:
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
