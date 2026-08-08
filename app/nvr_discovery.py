from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import xml.etree.ElementTree as ET

import httpx

from .database import NvrRecord
from .playback import nvr_live_source

LOGGER = logging.getLogger(__name__)


async def discover_channels(nvr: NvrRecord) -> list[dict[str, int | str]]:
    username = nvr.username
    password = nvr.password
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


async def probe_nvr_cameras(nvr: NvrRecord, channels_to_check: list[int]) -> dict[int, str]:
    """Returns a dictionary mapping channel number to its status ('online' or 'offline')"""
    if not channels_to_check:
        return {}
        
    username = nvr.username
    password = nvr.password
    base_url = f"http://{nvr.host}:{nvr.http_port}"
    auth = httpx.DigestAuth(username, password)
    
    status_map: dict[int, str] = {}
    
    async with httpx.AsyncClient(auth=auth, timeout=httpx.Timeout(15.0, connect=5.0), follow_redirects=False) as client:
        if nvr.vendor in {"dahua", "kbvision", "vantech"}:
            try:
                response = await client.get(
                    f"{base_url}/cgi-bin/devVideoInput.cgi",
                    params={"action": "getVideoLoss"}
                )
                response.raise_for_status()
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
                
    for ch in channels_to_check:
        if ch not in status_map:
            status_map[ch] = "unknown"
            
    return status_map


def _digest_header(
    method: str, url: str, username: str, password: str, challenge: str
) -> str | None:
    """Dựng header Digest từ challenge 401 của đầu ghi."""
    realm = re.search(r'realm="([^"]+)"', challenge)
    nonce = re.search(r'nonce="([^"]+)"', challenge)
    if not realm or not nonce:
        return None
    ha1 = hashlib.md5(
        f"{username}:{realm.group(1)}:{password}".encode()
    ).hexdigest()
    ha2 = hashlib.md5(f"{method}:{url}".encode()).hexdigest()
    response = hashlib.md5(f"{ha1}:{nonce.group(1)}:{ha2}".encode()).hexdigest()
    return (
        f'Authorization: Digest username="{username}", '
        f'realm="{realm.group(1)}", nonce="{nonce.group(1)}", '
        f'uri="{url}", response="{response}"\r\n'
    )


async def _describe_channel(
    nvr: NvrRecord, channel: int, timeout: float
) -> str:
    """Hỏi RTSP DESCRIBE một kênh; có SDP video nghĩa là kênh đang có hình."""
    writer = None
    try:
        url = nvr_live_source(nvr, channel, subtype=0)
        # Bỏ thông tin đăng nhập khỏi URL trong request line.
        path_url = re.sub(r"://[^@/]*@", "://", url)
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(nvr.host, nvr.rtsp_port), timeout
        )

        async def send(seq: int, auth: str = "") -> None:
            writer.write(
                (
                    f"DESCRIBE {path_url} RTSP/1.0\r\nCSeq: {seq}\r\n"
                    f"Accept: application/sdp\r\n{auth}\r\n"
                ).encode()
            )
            await writer.drain()

        await send(1)
        head = (await asyncio.wait_for(reader.read(4096), timeout)).decode(
            "utf8", "replace"
        )
        if " 401" in head.split("\r\n")[0]:
            auth = _digest_header(
                "DESCRIBE", path_url, nvr.username, nvr.password, head
            )
            if not auth:
                return "unknown"
            await send(2, auth)
            head = (await asyncio.wait_for(reader.read(8192), timeout)).decode(
                "utf8", "replace"
            )

        first_line = head.split("\r\n")[0]
        if " 200" in first_line and "m=video" in head:
            return "online"
        if " 401" in first_line or " 403" in first_line:
            return "unauthorized"
        return "offline"
    except asyncio.CancelledError:
        raise
    except Exception:
        # Hết giờ / từ chối kết nối = kênh không có tín hiệu.
        return "offline"
    finally:
        if writer is not None:
            writer.close()


async def check_nvr_credentials(
    nvr: NvrRecord, channel: int = 1, *, timeout: float = 6.0
) -> str:
    """Kiểm tra đầu ghi bằng RTSP DESCRIBE THẬT, không chỉ mở cổng TCP.

    Mở được cổng RTSP chưa chứng minh gì: đầu ghi vẫn nghe cổng khi mật khẩu
    sai, khi kênh đã bị xoá, hay khi hết slot kết nối. Trả về "online",
    "unauthorized" (sai tài khoản/mật khẩu), "offline" hoặc "unknown".
    """
    return await _describe_channel(nvr, channel, timeout)


async def probe_channels_rtsp(
    nvr: NvrRecord,
    channels: list[int],
    *,
    timeout: float = 6.0,
    concurrency: int = 12,
) -> dict[int, str]:
    """Dò tín hiệu thật của từng kênh qua RTSP.

    Dùng khi CGI của hãng không báo trạng thái — ví dụ NVR gom camera IP
    (getVideoLoss trả "Not Implemented") thì đây là cách duy nhất biết
    kênh nào thực sự có hình.
    """
    if not channels:
        return {}
    limiter = asyncio.Semaphore(max(1, concurrency))

    async def one(channel: int) -> tuple[int, str]:
        async with limiter:
            return channel, await _describe_channel(nvr, channel, timeout)

    results = await asyncio.gather(
        *(one(channel) for channel in channels), return_exceptions=True
    )
    return {
        item[0]: item[1]
        for item in results
        if isinstance(item, tuple)
    }
