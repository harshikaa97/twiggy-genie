import asyncio
from decimal import Decimal
from io import StringIO
from pathlib import Path

import httpx
import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from pydantic import ValidationError

from app.core.config import ROOT, Settings
from app.main import create_app
from app.models import Base, Diet, User, VegType


def test_health_without_database(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected database connection")

    monkeypatch.setattr(sa.engine.Engine, "connect", forbidden)
    settings = Settings(_env_file=None, app_env="test", cors_origins=["http://localhost:3000"])
    app = create_app(settings)
    assert app.title == "Twiggy Genie"

    async def exercise():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/health", headers={"Origin": "http://localhost:3000"})
            assert response.json() == {"status": "ok", "app_name": app.title, "environment": "test"}
            assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
            assert (await client.get("/missing")).json()["error"]["status"] == 404

    asyncio.run(exercise())


def test_settings(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert Settings.model_config["env_file"] == Path(__file__).resolve().parents[2] / ".env"
    monkeypatch.setenv("DEFAULT_BUDGET", "450.75")
    assert Settings(_env_file=None).default_budget == Decimal("450.75")
    monkeypatch.setenv("DELIVERY_SPEED_KMPH", "0")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_types_and_relationships():
    tables = Base.metadata.tables
    assert len(tables) == 10
    assert {x.value for x in Diet} == {"veg", "jain", "nonveg", "eggetarian"}
    assert {x.value for x in VegType} == {"veg", "egg", "nonveg"}
    assert User(email=" EXAMPLE@Example.COM ").email == "example@example.com"
    for table, field in [
        ("profiles", "default_budget"),
        ("dishes", "price"),
        ("order_confirmations", "cart_total"),
        ("orders", "total_amount"),
        ("order_items", "unit_price_snapshot"),
    ]:
        col = tables[table].c[field]
        assert col.type.python_type is Decimal and col.type.scale == 2
    assert tables["profiles"].c.address.nullable
    assert set(tables["dish_allergens"].primary_key.columns.keys()) == {"dish_id", "allergen"}
    assert tables["orders"].c.cart_id.unique and tables["orders"].c.confirmation_id.unique
    assert tables["cart_items"].c.dish_id.references(tables["dishes"].c.id)
    assert tables["orders"].c.placed_at.type.timezone


def test_postgres_revision_offline(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/offline_test")
    from app.core.config import get_settings

    get_settings.cache_clear()
    try:
        out = StringIO()
        config = Config(str(ROOT / "backend" / "alembic.ini"), output_buffer=out)
        command.upgrade(config, "head", sql=True)
        sql = out.getvalue()
        for table in Base.metadata.tables:
            assert f"CREATE TABLE {table} (" in sql
        for constraint in [
            "WHERE status = 'active'",
            "UNIQUE (cart_id, dish_id)",
            "quantity > 0",
            "NOT jain_friendly OR veg_type = 'veg'",
            "price >= 0",
            "default_budget >= 0",
        ]:
            assert constraint in sql
        command.downgrade(config, "0001_foundation:base", sql=True)
        for table in Base.metadata.tables:
            assert f"DROP TABLE {table};" in out.getvalue()
    finally:
        get_settings.cache_clear()
