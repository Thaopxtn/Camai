from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import write_audit
from ..database import get_session
from ..models import Setting, User
from ..security import require_permissions, verify_csrf


router = APIRouter(prefix="/settings", tags=["settings"])


class AIConfigSchema(BaseModel):
    confidence: float = Field(default=0.35, ge=0.05, le=0.95)
    iou: float = Field(default=0.5, ge=0.1, le=0.95)
    ocr_threshold: float = Field(default=0.62, ge=0.1, le=0.99)
    tracker: str = "botsort"
    runtime: str = "pytorch"
    device: str = "cpu"


@router.get("/ai")
async def get_ai_config(
    _: Annotated[User, Depends(require_permissions("ai:manage"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AIConfigSchema:
    setting = await session.scalar(select(Setting).where(Setting.key == "ai_config"))
    if not setting or not setting.value:
        return AIConfigSchema()
    return AIConfigSchema(**setting.value)


@router.put("/ai", dependencies=[Depends(verify_csrf)])
async def update_ai_config(
    payload: AIConfigSchema,
    request: Request,
    user: Annotated[User, Depends(require_permissions("ai:manage"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AIConfigSchema:
    setting = await session.scalar(select(Setting).where(Setting.key == "ai_config"))
    if not setting:
        setting = Setting(key="ai_config", value=payload.model_dump())
        session.add(setting)
    else:
        setting.value = payload.model_dump()
        
    await write_audit(session, request, user, "setting.update", "settings", "ai_config", setting.value)
    await session.commit()
    return AIConfigSchema(**setting.value)
