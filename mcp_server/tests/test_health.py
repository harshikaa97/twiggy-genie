from starlette.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


def test_health_endpoint_without_auth_or_commerce_api():
    settings = Settings(_env_file=None, app_env="test")
    app = create_app(settings)

    with TestClient(app, base_url="http://127.0.0.1:8001") as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "twiggy-genie-mcp",
        "environment": "test",
    }
