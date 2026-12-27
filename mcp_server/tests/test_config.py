from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_config_defaults():
    settings = Settings(_env_file=None)
    assert settings.app_env == "development"
    assert settings.log_level == "INFO"
    assert settings.mcp_host == "127.0.0.1"
    assert settings.mcp_port == 8001
    assert settings.commerce_api_base_url == "http://localhost:8000"
    assert settings.commerce_api_timeout_seconds == 10.0
    assert Settings.model_config["env_file"] == Path(__file__).resolve().parents[1] / ".env"


def test_config_reads_environment(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("MCP_HOST", "0.0.0.0")
    monkeypatch.setenv("MCP_PORT", "9100")
    monkeypatch.setenv("COMMERCE_API_BASE_URL", "https://api.example.com/")
    monkeypatch.setenv("COMMERCE_API_TIMEOUT_SECONDS", "2.5")

    settings = Settings(_env_file=None)

    assert settings.app_env == "test"
    assert settings.log_level == "DEBUG"
    assert settings.mcp_host == "0.0.0.0"
    assert settings.mcp_port == 9100
    assert settings.commerce_api_base_url == "https://api.example.com"
    assert settings.commerce_api_timeout_seconds == 2.5


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("MCP_PORT", "0"),
        ("MCP_PORT", "65536"),
        ("MCP_PORT", "not-a-port"),
        ("MCP_HOST", "   "),
        ("MCP_HOST", "bad host"),
        ("LOG_LEVEL", "TRACE"),
        ("COMMERCE_API_BASE_URL", "ftp://localhost:8000"),
        ("COMMERCE_API_BASE_URL", "not-a-url"),
        ("COMMERCE_API_BASE_URL", "http://user:pass@localhost:8000"),
        ("COMMERCE_API_BASE_URL", "http://localhost:8000?x=1"),
        ("COMMERCE_API_BASE_URL", "http://localhost:0"),
        ("COMMERCE_API_TIMEOUT_SECONDS", "0"),
        ("COMMERCE_API_TIMEOUT_SECONDS", "-5"),
        ("COMMERCE_API_TIMEOUT_SECONDS", "nan"),
        ("COMMERCE_API_TIMEOUT_SECONDS", "inf"),
    ],
)
def test_invalid_config_is_rejected(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
