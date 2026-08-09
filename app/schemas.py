from __future__ import annotations

import json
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

class NvrUpdate(StrictRequestModel):
    """Sửa một phần NVR; bỏ trống mật khẩu nghĩa là giữ nguyên mật khẩu cũ."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    vendor: Literal["dahua", "kbvision", "vantech", "hikvision"] | None = None
    host: str | None = Field(default=None, min_length=1, max_length=200)
    http_port: int | None = Field(default=None, ge=1, le=65535)
    tcp_port: int | None = Field(default=None, ge=1, le=65535)
    rtsp_port: int | None = Field(default=None, ge=1, le=65535)
    username: str | None = Field(default=None, min_length=1, max_length=100)
    password: str | None = Field(default=None, min_length=1, max_length=100)


class NvrPublic(BaseModel):
    id: str
    name: str
    vendor: str
    host: str
    http_port: int
    tcp_port: int
    rtsp_port: int
    username: str
    status: str
    last_seen_at: str | None = None
    camera_count: int = 0
    # Sức khoẻ thật: đếm bao nhiêu camera của đầu ghi này đang thực sự có luồng.
    # "NVR trực tuyến" mà 0/19 camera có hình là hỏng, chỉ nhìn status không thấy.
    cameras_streaming: int = 0
    cameras_enabled: int = 0
    # Lý do cụ thể khi kiểm tra hỏng: sai mật khẩu khác hẳn với không tới được.
    status_detail: str | None = None


class CameraCreate(StrictRequestModel):
    name: str = Field(min_length=1, max_length=100)
    location: str = Field(min_length=1, max_length=200)
    rtsp_url: str = Field(default="", max_length=2_048)
    nvr_id: str | None = None
    channel: int | None = None
    # "high" = luồng chính (nét, cho AI), "sub" = luồng phụ (nhẹ băng thông).
    quality: Literal["high", "sub"] = "high"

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


class NvrChannelProbe(StrictRequestModel):
    channels: list[int] = Field(min_length=1, max_length=256)
    timeout: float = Field(default=6.0, ge=1.0, le=20.0)


class NvrChannelImport(StrictRequestModel):
    channel: int = Field(ge=1, le=512)
    name: str = Field(default="", max_length=100)


class NvrImportRequest(StrictRequestModel):
    """Tạo hàng loạt camera từ các kênh đã chọn của một NVR."""

    channels: list[NvrChannelImport] = Field(min_length=1, max_length=128)
    location: str = Field(default="", max_length=200)
    quality: Literal["high", "sub"] = "high"


class CameraUpdate(StrictRequestModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    location: str | None = Field(default=None, min_length=1, max_length=200)
    enabled: bool | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    # Vùng nhận diện theo tỉ lệ 0-1. Danh sách rỗng = xoá vùng riêng, quay về
    # mặc định (nửa dưới khung hình).
    roi_polygon: list[list[float]] | None = None

    @field_validator("roi_polygon")
    @classmethod
    def validate_roi_polygon(
        cls, value: list[list[float]] | None
    ) -> list[list[float]] | None:
        if value is None or not value:
            return value
        if len(value) < 3:
            raise ValueError("Vùng nhận diện cần ít nhất 3 điểm")
        if len(value) > 40:
            raise ValueError("Vùng nhận diện tối đa 40 điểm")
        for point in value:
            if len(point) != 2:
                raise ValueError("Mỗi điểm phải có đúng 2 giá trị [x, y]")
            if not all(0.0 <= float(v) <= 1.0 for v in point):
                raise ValueError("Toạ độ vùng phải nằm trong khoảng 0-1")
        return [[float(p[0]), float(p[1])] for p in value]

    # Vùng BỎ QUA: danh sách nhiều đa giác. Bộ dò biển bắt cả chữ in chìm trên
    # video (tên camera, đồng hồ ngày giờ) và sinh ra biển rác, nên phải khoanh
    # những chỗ đó lại. Nhiều vùng vì chữ thường nằm rải ở vài góc.
    # Danh sách rỗng = xoá hết vùng bỏ qua.
    ignore_polygons: list[list[list[float]]] | None = None

    @field_validator("ignore_polygons")
    @classmethod
    def validate_ignore_polygons(
        cls, value: list[list[list[float]]] | None
    ) -> list[list[list[float]]] | None:
        if value is None or not value:
            return value
        if len(value) > 12:
            raise ValueError("Tối đa 12 vùng bỏ qua")
        ket_qua = []
        for polygon in value:
            if len(polygon) < 3:
                raise ValueError("Mỗi vùng bỏ qua cần ít nhất 3 điểm")
            if len(polygon) > 40:
                raise ValueError("Mỗi vùng bỏ qua tối đa 40 điểm")
            for point in polygon:
                if len(point) != 2:
                    raise ValueError("Mỗi điểm phải có đúng 2 giá trị [x, y]")
                if not all(0.0 <= float(v) <= 1.0 for v in point):
                    raise ValueError("Toạ độ vùng phải nằm trong khoảng 0-1")
            ket_qua.append([[float(p[0]), float(p[1])] for p in polygon])
        return ket_qua


class CameraBulkAction(StrictRequestModel):
    """Thao tác hàng loạt trên nhiều camera đã chọn."""

    ids: list[str] = Field(min_length=1, max_length=512)
    action: Literal["enable", "disable", "delete", "location"]
    location: str | None = Field(default=None, min_length=1, max_length=200)


class CameraPublic(BaseModel):
    id: str
    name: str
    location: str
    source_type: Literal["network", "file"]
    source_label: str
    nvr_id: str | None = None
    channel: int | None = None
    stream_key: str | None = None
    enabled: bool = True
    quality: Literal["high", "sub"] = "high"
    latitude: float | None = None
    longitude: float | None = None
    # None = chưa đặt riêng, worker dùng mặc định nửa dưới khung hình.
    roi_polygon: list[list[float]] | None = None
    ignore_polygons: list[list[list[float]]] | None = None


def _parse_roi(raw: Any) -> list[list[float]] | None:
    """Vùng lưu dạng chuỗi JSON. Hỏng thì coi như chưa đặt, đừng làm sập API."""
    if not raw:
        return None
    try:
        points = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return None
    if not isinstance(points, list) or len(points) < 3:
        return None
    return [[float(p[0]), float(p[1])] for p in points if len(p) == 2]


def _parse_ignore(raw: Any) -> list[list[list[float]]] | None:
    """Danh sách vùng bỏ qua, lưu dạng chuỗi JSON. Hỏng thì coi như chưa đặt."""
    if not raw:
        return None
    try:
        groups = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return None
    if not isinstance(groups, list):
        return None
    ket_qua = []
    for polygon in groups:
        if not isinstance(polygon, list) or len(polygon) < 3:
            continue
        ket_qua.append(
            [[float(p[0]), float(p[1])] for p in polygon if len(p) == 2]
        )
    return ket_qua or None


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
        nvr_id=camera.get("nvr_id"),
        channel=camera.get("channel"),
        stream_key=camera.get("stream_key"),
        enabled=bool(camera.get("enabled", 1)),
        quality="sub" if camera.get("quality") == "sub" else "high",
        latitude=camera.get("latitude"),
        longitude=camera.get("longitude"),
        roi_polygon=_parse_roi(camera.get("roi_polygon")),
        ignore_polygons=_parse_ignore(camera.get("ignore_polygons")),
    ).model_dump()
