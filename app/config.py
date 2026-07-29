from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, case_sensitive=False)

    data_dir: Path = Path("/data")
    ai_rtsp_url: str = "rtsp://go2rtc:8554/ai"
    go2rtc_rtsp_base: str = "rtsp://go2rtc:8554"
    go2rtc_url: str = "http://go2rtc:1984/go2rtc"
    camera_name: str = "Camera cổng chính"
    camera_location: str = "NVR - Kênh 1"
    app_timezone: str = "Asia/Bangkok"

    ai_enabled: bool = True
    ai_device: Literal["auto", "cpu", "cuda"] = "auto"
    ai_fps: float = Field(default=2.0, ge=0.1, le=30.0)
    ai_max_frame_width: int = Field(default=1920, ge=640, le=3840)
    ai_roi_y_min_ratio: float = Field(default=0.3, ge=0.0, le=0.9)
    ai_full_scan_interval_seconds: float = Field(default=2.0, ge=0.5, le=60.0)
    ai_motion_min_area_ratio: float = Field(default=0.001, ge=0.0, le=0.1)
    ai_min_ocr_confidence: float = Field(default=0.62, ge=0.0, le=1.0)
    ai_min_detection_confidence: float = Field(default=0.35, ge=0.0, le=1.0)
    ai_event_cooldown_seconds: int = Field(default=12, ge=1, le=3600)
    ai_track_timeout_seconds: float = Field(default=1.5, ge=0.5, le=30.0)
    ai_reconnect_seconds: int = Field(default=5, ge=1, le=120)
    vehicle_detection_enabled: bool = True
    vehicle_model_path: Path = Path(
        "/root/.cache/camai/yolo26s.pt"
    )
    vehicle_detection_confidence: float = Field(
        default=0.05, ge=0.01, le=1.0
    )
    vehicle_nms_iou: float = Field(default=0.50, ge=0.1, le=0.9)
    vehicle_detection_image_size: int = Field(
        default=1280, ge=320, le=2560
    )
    vehicle_max_detections: int = Field(
        default=500, ge=1, le=3000
    )
    vehicle_half_precision: bool = True
    vehicle_track_max_missed_frames: int = Field(default=4, ge=0, le=30)
    vehicle_tracking_video_lead_seconds: float = Field(
        default=0.45, ge=0.0, le=1.0
    )
    ai_cpu_threads: int = Field(default=2, ge=1, le=8)
    ai_resume_queue: bool = True
    ai_queue_max_items: int = Field(default=128, ge=1, le=10_000)
    ai_queue_max_retries: int = Field(default=3, ge=0, le=20)
    ai_file_loop: bool = False
    upload_max_bytes: int = 10 * 1024 * 1024

    @property
    def database_path(self) -> Path:
        return self.data_dir / "camai.sqlite3"

    @property
    def event_dir(self) -> Path:
        return self.data_dir / "events"


settings = Settings()
