from __future__ import annotations

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", case_sensitive=False)

    camai_api_url: str = "http://api:8000/api/v1"
    internal_ai_token: str = Field(min_length=24)
    go2rtc_rtsp_base: str = "rtsp://go2rtc:8554"
    event_data_dir: str = "/data/events"
    ai_model: str = "yolo11n.pt"
    ai_plate_model: str = "/models/license-plate.onnx"
    ai_helmet_model: str = ""
    ai_device: str = "cpu"
    ai_tracker: str = "botsort"
    ai_ocr_engine: str = "paddle"
    ai_fps: float = Field(default=3, ge=0.2, le=30)
    ai_confidence: float = Field(default=0.35, ge=0.05, le=0.95)
    ai_iou: float = Field(default=0.5, ge=0.1, le=0.95)
    ai_ocr_threshold: float = Field(default=0.62, ge=0.1, le=0.99)
    event_cooldown_seconds: float = Field(default=8, ge=1, le=300)

    @field_validator("ai_tracker")
    @classmethod
    def valid_tracker(cls, value: str) -> str:
        normalized = value.lower().replace("-", "")
        aliases = {"botsort": "botsort", "bytetrack": "bytetrack", "deepsort": "deepsort"}
        if normalized not in aliases:
            raise ValueError("AI_TRACKER must be botsort, bytetrack or deepsort")
        return aliases[normalized]

    @field_validator("ai_ocr_engine")
    @classmethod
    def valid_ocr(cls, value: str) -> str:
        normalized = value.lower()
        if normalized not in {"paddle", "easyocr"}:
            raise ValueError("AI_OCR_ENGINE must be paddle or easyocr")
        return normalized


settings = Settings()
