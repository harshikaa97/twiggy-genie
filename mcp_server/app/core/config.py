from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_env: str = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    mcp_host: str = "127.0.0.1"
    mcp_port: int = Field(default=8001, ge=1, le=65535)
    commerce_api_base_url: str = "http://localhost:8000"
    commerce_api_timeout_seconds: float = Field(default=10.0, gt=0, allow_inf_nan=False)
    order_placement_enabled: bool = False

    @field_validator("mcp_host")
    @classmethod
    def validate_mcp_host(cls, value: str) -> str:
        host = value.strip()
        if not host or any(character.isspace() for character in host):
            raise ValueError("MCP_HOST must be a non-empty host name or address")
        return host

    @field_validator("commerce_api_base_url")
    @classmethod
    def validate_commerce_api_base_url(cls, value: str) -> str:
        raw = value.strip()
        if not raw or any(character.isspace() for character in raw):
            raise ValueError("COMMERCE_API_BASE_URL must be an HTTP or HTTPS URL")
        parts = urlsplit(raw)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("COMMERCE_API_BASE_URL must be an HTTP or HTTPS URL")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError(
                "COMMERCE_API_BASE_URL must not contain credentials, query or fragment"
            )
        try:
            if parts.port is not None and parts.port < 1:
                raise ValueError
        except ValueError as exc:
            raise ValueError("COMMERCE_API_BASE_URL has an invalid port") from exc
        return raw.rstrip("/")


@lru_cache
def get_settings() -> Settings:
    return Settings()
