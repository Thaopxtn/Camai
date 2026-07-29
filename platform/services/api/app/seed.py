from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import settings
from .models import AIModel, Camera, Nvr, Permission, Role, Setting, Stream, User
from .security import encrypt_secret, hash_password


PERMISSIONS = {
    "live:view": "Xem camera trực tiếp",
    "events:view": "Xem và tìm kiếm sự kiện",
    "events:export": "Xuất dữ liệu sự kiện",
    "watchlist:manage": "Quản lý danh sách giám sát",
    "infrastructure:manage": "Quản lý NVR và camera",
    "ai:manage": "Quản lý mô hình và cấu hình AI",
    "users:manage": "Quản lý người dùng và phân quyền",
    "audit:view": "Xem nhật ký kiểm toán",
}


async def seed_database(session: AsyncSession) -> None:
    permissions: list[Permission] = []
    for code, description in PERMISSIONS.items():
        item = await session.scalar(select(Permission).where(Permission.code == code))
        if item is None:
            item = Permission(code=code, description=description)
            session.add(item)
        permissions.append(item)
    await session.flush()

    admin_role = await session.scalar(select(Role).where(Role.name == "administrator"))
    if admin_role is None:
        admin_role = Role(name="administrator", description="Toàn quyền quản trị", permissions=permissions)
        session.add(admin_role)
    else:
        admin_role.permissions = permissions

    if settings.bootstrap_admin_password:
        admin = await session.scalar(select(User).where(User.email == settings.bootstrap_admin_email.lower()))
        if admin is None:
            admin = User(
                email=settings.bootstrap_admin_email.lower(),
                display_name="Quản trị CamAI",
                password_hash=hash_password(settings.bootstrap_admin_password),
                department="Quản trị hệ thống",
                roles=[admin_role],
            )
            session.add(admin)

    if await session.scalar(select(Setting).where(Setting.key == "ai_config")) is None:
        session.add(Setting(
            key="ai_config",
            value={
                "confidence": 0.35,
                "iou": 0.5,
                "ocr_threshold": 0.62,
                "tracker": "botsort",
                "runtime": "pytorch",
                "device": "cpu"
            }
        ))

    for size in ("n", "s", "m", "l", "x"):
        name = f"yolo11{size}"
        if await session.scalar(select(AIModel).where(AIModel.name == name)) is None:
            session.add(AIModel(
                name=name,
                task="vehicle_detection",
                family="ultralytics-yolo11",
                version="11",
                artifact_path=f"{name}.pt",
                runtime="pytorch",
                device="cpu",
                enabled=size == "n",
                config={"tracker": "botsort", "imgsz": 640, "confidence": 0.35, "iou": 0.5},
            ))

    if settings.nvr_host and settings.nvr_username and settings.nvr_password:
        nvr = await session.scalar(select(Nvr).where(Nvr.host == settings.nvr_host, Nvr.rtsp_port == settings.nvr_rtsp_port))
        if nvr is None:
            nvr = Nvr(
                name="NVR mẫu",
                vendor="dahua",
                host=settings.nvr_host,
                http_port=settings.nvr_http_port,
                tcp_port=settings.nvr_tcp_port,
                rtsp_port=settings.nvr_rtsp_port,
                username_encrypted=encrypt_secret(settings.nvr_username),
                password_encrypted=encrypt_secret(settings.nvr_password),
                status="online",
            )
            session.add(nvr)
            await session.flush()
            camera = Camera(
                nvr_id=nvr.id,
                name=settings.camera_name,
                location=settings.camera_location,
                channel=settings.nvr_channel,
                stream_key="live",
                status="online",
                ai_enabled=True,
            )
            session.add(camera)
            await session.flush()
            session.add(Stream(camera_id=camera.id, kind="live", go2rtc_name="live", codec="h264", enabled=True))

    await session.commit()
