from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import httpx

from .models import Nvr
from .security import decrypt_secret


async def discover_channels(nvr: Nvr) -> list[dict[str, int | str]]:
    username = decrypt_secret(nvr.username_encrypted)
    password = decrypt_secret(nvr.password_encrypted)
    base_url = f"http://{nvr.host}:{nvr.http_port}"
    auth = httpx.DigestAuth(username, password)
    async with httpx.AsyncClient(auth=auth, timeout=httpx.Timeout(30.0, connect=10.0), follow_redirects=False) as client:
        if nvr.vendor in {"dahua", "kbvision", "vantech"}:
            response = await client.get(
                f"{base_url}/cgi-bin/configManager.cgi",
                params={"action": "getConfig", "name": "ChannelTitle"},
            )
            response.raise_for_status()
            channels: list[dict[str, int | str]] = []
            pattern = re.compile(r"ChannelTitle\[(\d+)]\.Name=(.*)")
            for line in response.text.splitlines():
                match = pattern.search(line.strip())
                if match:
                    channel = int(match.group(1)) + 1
                    channels.append({"channel": channel, "name": match.group(2).strip() or f"Camera {channel}"})
            return channels

        if nvr.vendor == "hikvision":
            response = await client.get(f"{base_url}/ISAPI/System/Video/inputs/channels")
            response.raise_for_status()
            root = ET.fromstring(response.content)
            channels = []
            for element in root.iter():
                if element.tag.rsplit("}", 1)[-1] != "VideoInputChannel":
                    continue
                values = {child.tag.rsplit("}", 1)[-1]: (child.text or "") for child in element}
                channel = int(values.get("id", "0") or 0)
                if channel > 0:
                    channels.append({"channel": channel, "name": values.get("name") or f"Camera {channel}"})
            return channels

    raise ValueError(f"Tự động dò kênh chưa hỗ trợ NVR {nvr.vendor}")


async def probe_nvr_cameras(nvr: Nvr, channels_to_check: list[int]) -> dict[int, str]:
    """Returns a dictionary mapping channel number to its status ('online' or 'offline')"""
    if not channels_to_check:
        return {}
        
    username = decrypt_secret(nvr.username_encrypted)
    password = decrypt_secret(nvr.password_encrypted)
    base_url = f"http://{nvr.host}:{nvr.http_port}"
    auth = httpx.DigestAuth(username, password)
    
    status_map: dict[int, str] = {}
    
    async with httpx.AsyncClient(auth=auth, timeout=httpx.Timeout(15.0, connect=5.0), follow_redirects=False) as client:
        if nvr.vendor in {"dahua", "kbvision", "vantech"}:
            try:
                # Query VideoLoss status which tells if camera is connected (false = online, true = offline)
                response = await client.get(
                    f"{base_url}/cgi-bin/devVideoInput.cgi",
                    params={"action": "getVideoLoss"}
                )
                response.raise_for_status()
                # Parse something like: videoLoss[0].State=false
                pattern = re.compile(r"videoLoss\[(\d+)]\.State=(true|false)", re.IGNORECASE)
                for line in response.text.splitlines():
                    match = pattern.search(line.strip())
                    if match:
                        channel = int(match.group(1)) + 1
                        is_lost = match.group(2).lower() == "true"
                        status_map[channel] = "offline" if is_lost else "online"
            except Exception:
                pass
                
        elif nvr.vendor == "hikvision":
            try:
                # Check video inputs status
                response = await client.get(f"{base_url}/ISAPI/System/Video/inputs/channels")
                response.raise_for_status()
                root = ET.fromstring(response.content)
                for element in root.iter():
                    if element.tag.rsplit("}", 1)[-1] != "VideoInputChannel":
                        continue
                    values = {child.tag.rsplit("}", 1)[-1]: (child.text or "") for child in element}
                    channel = int(values.get("id", "0") or 0)
                    enabled = values.get("videoInputEnabled", "false").lower() == "true"
                    if channel > 0:
                        status_map[channel] = "online" if enabled else "offline"
            except Exception:
                pass
                
    # Fallback for unknown vendors or failed queries: mark as unknown if not present
    for ch in channels_to_check:
        if ch not in status_map:
            status_map[ch] = "unknown"
            
    return status_map
