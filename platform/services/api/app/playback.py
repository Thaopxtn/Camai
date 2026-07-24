from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

from .config import settings
from .models import Camera, Nvr, Playback
from .security import decrypt_secret


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _authority(nvr: Nvr) -> str:
    username = quote(decrypt_secret(nvr.username_encrypted), safe="")
    password = quote(decrypt_secret(nvr.password_encrypted), safe="")
    host = f"[{nvr.host}]" if ":" in nvr.host and not nvr.host.startswith("[") else nvr.host
    return f"{username}:{password}@{host}:{nvr.rtsp_port}"


def nvr_playback_source(nvr: Nvr, camera: Camera, playback: Playback) -> str:
    authority = _authority(nvr)
    if nvr.vendor in {"dahua", "kbvision", "vantech"}:
        local_tz = ZoneInfo(settings.nvr_timezone)
        start = _aware(playback.start_at).astimezone(local_tz).strftime("%Y_%m_%d_%H_%M_%S")
        end = _aware(playback.end_at).astimezone(local_tz).strftime("%Y_%m_%d_%H_%M_%S")
        return (
            f"rtsp://{authority}/cam/playback?channel={camera.channel}&subtype=0"
            f"&recordtype=0&starttime={start}&endtime={end}"
        )
    if nvr.vendor == "hikvision":
        start = _aware(playback.start_at).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        end = _aware(playback.end_at).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        track_id = camera.channel * 100 + 1
        return f"rtsp://{authority}/Streaming/tracks/{track_id}?starttime={start}&endtime={end}"
    if playback.provider_reference.startswith("rtsp://"):
        return playback.provider_reference
    raise ValueError(f"Playback chưa hỗ trợ cho NVR {nvr.vendor}")


def nvr_live_source(nvr: Nvr, channel: int, subtype: int = 1) -> str:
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
