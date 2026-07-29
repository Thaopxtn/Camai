from __future__ import annotations

from urllib.parse import quote
import httpx

from .config import settings
from .database import NvrRecord


def _authority(nvr: NvrRecord) -> str:
    username = quote(nvr.username, safe="")
    password = quote(nvr.password, safe="")
    host = f"[{nvr.host}]" if ":" in nvr.host and not nvr.host.startswith("[") else nvr.host
    return f"{username}:{password}@{host}:{nvr.rtsp_port}"


def nvr_live_source(nvr: NvrRecord, channel: int, subtype: int = 1) -> str:
    authority = _authority(nvr)
    if nvr.vendor in {"dahua", "kbvision", "vantech"}:
        return f"rtsp://{authority}/cam/realmonitor?channel={channel}&subtype={subtype}"
    if nvr.vendor == "hikvision":
        stream_id = channel * 100 + (2 if subtype else 1)
        return f"rtsp://{authority}/Streaming/channels/{stream_id}"
    raise ValueError(f"Tạo RTSP tự động chưa hỗ trợ NVR {nvr.vendor}")


async def register_go2rtc_stream(name: str, source: str) -> None:
    async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=4.0)) as client:
        response = await client.put(
            f"{settings.go2rtc_url}/api/streams",
            params=[("name", name), ("src", source)],
        )
        response.raise_for_status()
