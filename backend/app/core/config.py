from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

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
    cors_origins: list[str] = []
    evaluation_tokens_enabled: bool = True
    confirmation_ttl_seconds: int = Field(default=300, gt=0)
    default_budget: Decimal = Field(default=Decimal("500"), ge=0)
    delivery_speed_kmph: float = Field(default=25, gt=0, allow_inf_nan=False)
    delivery_road_factor: float = Field(default=1.3, ge=1, allow_inf_nan=False)
    order_simulation_interval_seconds: int = Field(default=30, gt=0)
    order_simulation_demo_mode: bool = False
    order_simulation_fast_demo: bool = False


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
