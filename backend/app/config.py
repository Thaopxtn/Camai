from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, case_sensitive=False)

    data_dir: Path = Path("/data")
    ai_rtsp_url: str = "rtsp://go2rtc:8554/ai"
    go2rtc_url: str = "http://go2rtc:1984/go2rtc"
    camera_name: str = "Camera cổng chính"
    camera_location: str = "NVR - Kênh 1"
    app_timezone: str = "Asia/Bangkok"

    ai_enabled: bool = True
    ai_device: str = "cpu"
    ai_fps: float = Field(default=20.0, ge=0.1, le=30.0)
    ai_max_frame_width: int = Field(default=1280, ge=640, le=3840)
    ai_roi_y_min_ratio: float = Field(default=0.3, ge=0.0, le=0.9)
    ai_min_ocr_confidence: float = Field(default=0.62, ge=0.0, le=1.0)
    ai_min_detection_confidence: float = Field(default=0.35, ge=0.0, le=1.0)
    ai_event_cooldown_seconds: int = Field(default=12, ge=1, le=3600)
    ai_reconnect_seconds: int = Field(default=5, ge=1, le=120)
    ai_yolo_model: str = Field(default="yolov8n.pt")
    upload_max_bytes: int = 10 * 1024 * 1024

    @property
    def database_path(self) -> Path:
        return self.data_dir / "camai.sqlite3"

    @property
    def event_dir(self) -> Path:
        return self.data_dir / "events"


settings = Settings()
