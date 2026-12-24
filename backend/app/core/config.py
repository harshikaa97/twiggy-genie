import json
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True
    )

    app_env: str = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    database_url: SecretStr = SecretStr("postgresql+psycopg://localhost/twiggy_genie")
    jwt_secret_key: SecretStr | None = None
    jwt_algorithm: Literal["HS256"] = "HS256"
    access_token_expire_minutes: int = Field(default=30, gt=0)
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)
    evaluation_tokens_enabled: bool = True
    confirmation_ttl_seconds: int = Field(default=300, gt=0)
    default_budget: Decimal = Field(default=Decimal("500"), ge=0)
    delivery_speed_kmph: float = Field(default=25, gt=0, allow_inf_nan=False)
    delivery_road_factor: float = Field(default=1.3, ge=1, allow_inf_nan=False)
    order_simulation_interval_seconds: int = Field(default=30, gt=0)
    order_simulation_demo_mode: bool = False
    order_simulation_fast_demo: bool = False

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: object) -> list[str]:
        if value is None:
            return []
        if isinstance(value, list):
            raw_origins = value
        elif isinstance(value, str):
            text = value.strip()
            if not text:
                return []
            if text[0] in {'"', "'"} or text[-1] in {'"', "'"}:
                if len(text) < 2 or text[0] != text[-1]:
                    raise ValueError("CORS_ORIGINS contains unmatched quotation marks")
                text = text[1:-1].strip()
                if not text:
                    return []
            if text.startswith("["):
                try:
                    raw_origins = json.loads(text)
                except json.JSONDecodeError as exc:
                    raise ValueError("CORS_ORIGINS must be a valid JSON array") from exc
                if not isinstance(raw_origins, list):
                    raise ValueError("CORS_ORIGINS JSON value must be an array")
            elif "," in text:
                raw_origins = text.split(",")
            else:
                raw_origins = [text]
        else:
            raise ValueError("CORS_ORIGINS must be a list or string")

        origins: list[str] = []
        for raw_origin in raw_origins:
            if not isinstance(raw_origin, str):
                raise ValueError("CORS_ORIGINS entries must be strings")
            origin = raw_origin.strip()
            if not origin:
                raise ValueError("CORS_ORIGINS entries must not be empty")
            if origin == "*":
                origins.append(origin)
                continue
            if any(character.isspace() for character in origin):
                raise ValueError("CORS_ORIGINS contains an invalid origin")
            parts = urlsplit(origin)
            if parts.scheme not in {"http", "https"} or not parts.netloc:
                raise ValueError("CORS_ORIGINS entries must be HTTP or HTTPS origins")
            if parts.path or parts.query or parts.fragment or parts.username or parts.password:
                raise ValueError("CORS_ORIGINS entries must contain only an origin")
            try:
                if parts.hostname is None or parts.port is not None and parts.port < 0:
                    raise ValueError
            except ValueError as exc:
                raise ValueError("CORS_ORIGINS contains an invalid origin") from exc
            origins.append(origin)
        return origins


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    if settings.app_env.strip().lower() not in {"development", "test"}:
        validate_production_settings(settings)
    return settings


def validate_production_settings(settings: Settings) -> None:
    """Fail startup for deployment settings that would be unsafe or ambiguous."""
    database = settings.database_url.get_secret_value().strip()
    if database == "postgresql+psycopg://localhost/twiggy_genie":
        raise ValueError("DATABASE_URL must be explicitly configured outside development/test")
    if not settings.cors_origins:
        raise ValueError("CORS_ORIGINS must contain at least one explicit origin in production")
    if any(origin == "*" or "*" in origin for origin in settings.cors_origins):
        raise ValueError("CORS_ORIGINS wildcard is not allowed in production")
