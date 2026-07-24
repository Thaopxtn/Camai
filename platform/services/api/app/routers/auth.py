from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import write_audit
from ..config import settings
from ..database import get_session
from ..models import RefreshSession, User
from ..schemas import LoginRequest, SessionPublic, UserPublic
from ..security import (
    create_access_token,
    get_current_user,
    new_csrf_token,
    new_refresh_token,
    token_digest,
    user_permissions,
    verify_csrf,
    verify_password,
)


router = APIRouter(prefix="/auth", tags=["authentication"])


def public_user(user: User) -> UserPublic:
    return UserPublic(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        department=user.department,
        roles=sorted(role.name for role in user.roles),
        permissions=sorted(user_permissions(user)),
    )


def set_session_cookies(response: Response, access: str, refresh: str, csrf: str) -> None:
    common = {"secure": settings.session_cookie_secure, "samesite": "lax"}
    response.set_cookie(
        "camai_access", access, httponly=True, max_age=settings.access_token_minutes * 60,
        path="/", **common,
    )
    response.set_cookie(
        "camai_refresh", refresh, httponly=True, max_age=settings.refresh_token_days * 86400,
        path="/api/v1/auth", **common,
    )
    response.set_cookie(
        "camai_csrf", csrf, httponly=False, max_age=settings.refresh_token_days * 86400,
        path="/", **common,
    )


def clear_session_cookies(response: Response) -> None:
    response.delete_cookie("camai_access", path="/")
    response.delete_cookie("camai_refresh", path="/api/v1/auth")
    response.delete_cookie("camai_csrf", path="/")


@router.post("/login", response_model=SessionPublic)
async def login(payload: LoginRequest, request: Request, response: Response, session: Annotated[AsyncSession, Depends(get_session)]) -> SessionPublic:
    user = await session.scalar(select(User).where(User.email == payload.email.lower(), User.is_active.is_(True)))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Email hoặc mật khẩu không đúng")
    access, _ = create_access_token(user.id)
    refresh = new_refresh_token()
    expires = datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_days)
    client_ip = request.client.host if request.client else ""
    session.add(RefreshSession(
        user_id=user.id,
        token_hash=token_digest(refresh),
        expires_at=expires,
        user_agent=request.headers.get("user-agent", "")[:255],
        ip_address=client_ip[:64],
    ))
    user.last_login_at = datetime.now(timezone.utc)
    await write_audit(session, request, user, "auth.login", "user", str(user.id))
    await session.commit()
    set_session_cookies(response, access, refresh, new_csrf_token())
    return SessionPublic(user=public_user(user), expires_in=settings.access_token_minutes * 60)


@router.post("/refresh", response_model=SessionPublic, dependencies=[Depends(verify_csrf)])
async def refresh_session(
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
    refresh_cookie: Annotated[str | None, Cookie(alias="camai_refresh")] = None,
) -> SessionPublic:
    if not refresh_cookie:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Không có refresh token")
    now = datetime.now(timezone.utc)
    stored = await session.scalar(select(RefreshSession).where(
        RefreshSession.token_hash == token_digest(refresh_cookie),
        RefreshSession.revoked_at.is_(None),
        RefreshSession.expires_at > now,
    ))
    if stored is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token không hợp lệ")
    user = await session.scalar(select(User).where(User.id == stored.user_id, User.is_active.is_(True)))
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Tài khoản không hoạt động")
    stored.revoked_at = now
    replacement = new_refresh_token()
    session.add(RefreshSession(
        user_id=user.id,
        token_hash=token_digest(replacement),
        expires_at=now + timedelta(days=settings.refresh_token_days),
        user_agent=request.headers.get("user-agent", "")[:255],
        ip_address=(request.client.host if request.client else "")[:64],
    ))
    await session.commit()
    access, _ = create_access_token(user.id)
    set_session_cookies(response, access, replacement, new_csrf_token())
    return SessionPublic(user=public_user(user), expires_in=settings.access_token_minutes * 60)


@router.post("/logout", status_code=204, dependencies=[Depends(verify_csrf)])
async def logout(
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
    refresh_cookie: Annotated[str | None, Cookie(alias="camai_refresh")] = None,
) -> None:
    if refresh_cookie:
        stored = await session.scalar(select(RefreshSession).where(RefreshSession.token_hash == token_digest(refresh_cookie)))
        if stored and stored.revoked_at is None:
            stored.revoked_at = datetime.now(timezone.utc)
            await write_audit(session, request, None, "auth.logout", "refresh_session", str(stored.id))
            await session.commit()
    clear_session_cookies(response)


@router.get("/me", response_model=UserPublic)
async def me(user: Annotated[User, Depends(get_current_user)]) -> UserPublic:
    return public_user(user)


@router.get("/verify", status_code=204)
async def verify_session(_: Annotated[User, Depends(get_current_user)]) -> None:
    return None
