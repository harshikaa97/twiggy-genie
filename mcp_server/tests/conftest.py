import pytest

CONFIG_ENV_VARS = [
    "APP_ENV",
    "LOG_LEVEL",
    "MCP_HOST",
    "MCP_PORT",
    "COMMERCE_API_BASE_URL",
    "COMMERCE_API_TIMEOUT_SECONDS",
]


@pytest.fixture(autouse=True)
def clean_config_env(monkeypatch):
    for name in CONFIG_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
