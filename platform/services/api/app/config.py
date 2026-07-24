from __future__ import annotations

from functools import cached_property
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    app_env: Literal["development", "test", "production"] = "development"
    app_name: str = "CamAI V2"
    database_url: str = "sqlite+aiosqlite:///./camai-v2.db"
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "amqp://guest:guest@localhost:5672//"
    jwt_secret: str = Field(default="development-only-change-me-32-bytes", min_length=32)
    credential_encryption_key: str = ""
    internal_ai_token: str = Field(default="development-ai-token-change-me-now", min_length=24)
    jwt_issuer: str = "camai"
    jwt_audience: str = "camai-console"
    access_token_minutes: int = Field(default=15, ge=2, le=60)
    refresh_token_days: int = Field(default=7, ge=1, le=30)
    session_cookie_secure: bool = False
    allowed_hosts: Annotated[list[str], NoDecode] = ["localhost", "127.0.0.1"]
    allowed_origins: Annotated[list[str], NoDecode] = ["http://localhost:8090", "http://127.0.0.1:8090"]
    go2rtc_url: str = "http://go2rtc:1984/go2rtc"
    event_data_dir: str = "/data/events"
    nvr_timezone: str = "Asia/Ho_Chi_Minh"
    bootstrap_admin_email: str = "admin@camai.vn"
    bootstrap_admin_password: str = ""
    nvr_host: str = ""
    nvr_http_port: int = 8001
    nvr_tcp_port: int = 37771
    nvr_rtsp_port: int = 554
    nvr_username: str = ""
    nvr_password: str = ""
    nvr_channel: int = 1
    camera_name: str = "Camera cổng chính"
    camera_location: str = "Chưa cấu hình"
    sentry_dsn: str = ""

    @field_validator("allowed_hosts", "allowed_origins", mode="before")
    @classmethod
    def split_csv(cls, value):
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value

    @cached_property
    def is_production(self) -> bool:
        return self.app_env == "production"


settings = Settings()
