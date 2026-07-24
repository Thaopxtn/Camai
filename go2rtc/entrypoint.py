"""Render a go2rtc config without persisting NVR credentials on the host."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import quote


HOST_PATTERN = re.compile(r"^[A-Za-z0-9.-]+$")
CANDIDATE_PATTERN = re.compile(r"^(?:[A-Za-z0-9.:-]+|stun:\d+)$")


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"Missing required environment variable: {name}")
    return value


def bounded_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.environ.get(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise SystemExit(f"{name} must be an integer") from exc
    if not minimum <= value <= maximum:
        raise SystemExit(f"{name} must be between {minimum} and {maximum}")
    return value


def rtsp_url(subtype: int) -> str:
    host = required("NVR_HOST")
    if not HOST_PATTERN.fullmatch(host):
        raise SystemExit("NVR_HOST contains unsupported characters")

    port = bounded_int("NVR_RTSP_PORT", 554, 1, 65535)
    channel = bounded_int("NVR_CHANNEL", 1, 1, 256)
    username = quote(required("NVR_USERNAME"), safe="")
    password = quote(required("NVR_PASSWORD"), safe="")
    return (
        f"rtsp://{username}:{password}@{host}:{port}/cam/realmonitor"
        f"?channel={channel}&subtype={subtype}"
    )


def main() -> None:
    live_subtype = bounded_int("NVR_LIVE_SUBTYPE", 1, 0, 2)
    ai_subtype = bounded_int("NVR_AI_SUBTYPE", 0, 0, 2)
    candidate = os.environ.get("WEBRTC_CANDIDATE", "127.0.0.1:8555").strip()
    if candidate and not CANDIDATE_PATTERN.fullmatch(candidate):
        raise SystemExit("WEBRTC_CANDIDATE contains unsupported characters")

    config = {
        "api": {
            "listen": ":1984",
            "base_path": "/go2rtc",
        },
        "rtsp": {"listen": ":8554"},
        "webrtc": {
            "listen": ":8555",
            "candidates": [candidate] if candidate else [],
        },
        "streams": {
            "live": f"ffmpeg:{rtsp_url(live_subtype)}#video=h264",
            "ai": rtsp_url(ai_subtype),
        },
        "log": {"format": "text", "level": "info"},
    }

    config_path = Path("/tmp/go2rtc.yaml")
    config_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    os.execvp("go2rtc", ["go2rtc", "-config", str(config_path)])


if __name__ == "__main__":
    main()
