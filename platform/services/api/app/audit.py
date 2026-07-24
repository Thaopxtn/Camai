from __future__ import annotations

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from .models import AuditLog, User


async def write_audit(
    session: AsyncSession,
    request: Request,
    user: User | None,
    action: str,
    resource_type: str,
    resource_id: str = "",
    details: dict | None = None,
) -> None:
    forwarded = request.headers.get("x-forwarded-for", "")
    client_ip = forwarded.split(",", 1)[0].strip() if forwarded else (request.client.host if request.client else "")
    session.add(AuditLog(
        user_id=user.id if user else None,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        ip_address=client_ip[:64],
        trace_id=getattr(request.state, "trace_id", ""),
        details=details or {},
    ))
