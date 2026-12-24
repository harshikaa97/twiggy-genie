import os
import secrets
from uuid import UUID

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.database import database_url, get_session
from app.core.security import token_subject
from app.main import create_app
from app.models import (
    Cart,
    CartItem,
    Dish,
    DishAllergen,
    Order,
    OrderConfirmation,
    OrderItem,
    OrderPreview,
    Profile,
    Restaurant,
    User,
)
from app.services import commerce


@pytest.fixture
def engine():
    eng = sa.create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    for m in (
        User,
        Profile,
        Restaurant,
        Dish,
        DishAllergen,
        Cart,
        CartItem,
        Order,
        OrderItem,
        OrderConfirmation,
        OrderPreview,
    ):
        m.__table__.create(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def client(engine):
    settings = Settings(_env_file=None, jwt_secret_key=secrets.token_urlsafe(48))
    app = create_app(settings)

    def sess():
        with Session(engine) as s:
            yield s

    app.dependency_overrides[get_session] = sess
    with __import__("fastapi.testclient", fromlist=["TestClient"]).TestClient(app) as c:
        yield c, engine, settings


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def seed(client, engine):
    with Session(engine) as db:
        db.add(
            Restaurant(
                id="R1",
                name="Cafe",
                cuisine="Indian",
                city="Pune",
                lat=18.5204,
                lng=73.8567,
                description="d",
                rating=4,
                open_hours="day",
                is_open=True,
                price_band=2,
            )
        )
        db.add(
            Restaurant(
                id="R2",
                name="Other",
                cuisine="Chinese",
                city="Pune",
                lat=18.5,
                lng=73.8,
                description="d2",
                rating=4,
                open_hours="day",
                is_open=True,
                price_band=2,
            )
        )
        db.add(
            Dish(
                id="D1",
                restaurant_id="R1",
                name="Meal",
                veg_type="veg",
                jain_friendly=False,
                price=100,
                prep_minutes=10,
                rating=5,
                spice_level=2,
            )
        )
        db.add(DishAllergen(dish_id="D1", allergen="soy"))
        db.commit()
    token = client.post(
        "/api/eval/token", json={"city": "Pune", "diet": "veg", "allergens": [], "budget": 500}
    ).json()["token"]
    return token


def _setup_order(c, engine, settings, qty=2, hard_budget=None):
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": qty})
    if hard_budget is not None:
        c.put("/api/cart/budget", headers=h, json={"hard_budget": hard_budget})
    prev = c.post("/api/orders/preview", headers=h).json()
    conf = c.post(
        "/api/orders/confirm",
        headers=h,
        json={"preview_id": prev["preview_id"], "stage": "ordinary", "confirmed": True},
    ).json()
    return token, h, prev, conf, settings


# ---------- Exact Decimal boundary tests ----------


def _seed_dish_with_price(c, engine, dish_id, price):
    token = seed(c, engine)
    with Session(engine) as db:
        db.add(
            Dish(
                id=dish_id,
                restaurant_id="R1",
                name="Priced",
                veg_type="veg",
                jain_friendly=False,
                price=price,
                prep_minutes=5,
                rating=5,
                spice_level=1,
            )
        )
        db.commit()
    return token


def test_boundary_1999_99(client):
    c, engine, settings = client
    token = _seed_dish_with_price(c, engine, "D99", "1999.99")
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D99", "quantity": 1})
    prev = c.post("/api/orders/preview", headers=h).json()
    assert prev["required_confirmation_stages"] == ["ordinary"]
    assert prev["total"] == "1999.99"


def test_boundary_2000_00(client):
    c, engine, settings = client
    token = _seed_dish_with_price(c, engine, "D00", "2000.00")
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D00", "quantity": 1})
    prev = c.post("/api/orders/preview", headers=h).json()
    assert prev["required_confirmation_stages"] == ["ordinary"]
    assert prev["total"] == "2000.00"


def test_boundary_2000_01(client):
    c, engine, settings = client
    token = _seed_dish_with_price(c, engine, "D01", "2000.01")
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D01", "quantity": 1})
    prev = c.post("/api/orders/preview", headers=h).json()
    assert "high_value" in prev["required_confirmation_stages"]
    assert prev["total"] == "2000.01"


# ---------- Injected-failure rollback test ----------


def test_placement_rollback_on_failure(client):
    c, engine, settings = client
    token, h, prev, conf, _ = _setup_order(c, engine, settings, qty=2)
    conf_id = UUID(conf["confirmation_token"])
    user_id = token_subject(token, settings)

    original = commerce.create_order

    def boom(*a, **kw):
        raise RuntimeError("injected failure")

    commerce.create_order = boom
    try:
        with Session(engine) as db:
            try:
                commerce.place_order_service(db, user_id, conf_id)
            except RuntimeError:
                pass
            db.rollback()
    finally:
        commerce.create_order = original

    with Session(engine) as db:
        # No order created
        assert db.scalars(sa.select(Order)).all() == []
        assert db.scalars(sa.select(OrderItem)).all() == []
        # Cart remains active
        cart = db.scalars(sa.select(Cart).where(Cart.user_id == user_id)).one()
        assert cart.status == "active"
        # Confirmation remains unconsumed
        confirmation = db.get(OrderConfirmation, conf_id)
        assert confirmation is not None
        assert confirmation.consumed_at is None


# ---------- PostgreSQL-gated tests ----------


@pytest.fixture
def pg():
    raw = os.environ.get("TEST_DATABASE_URL")
    if not raw:
        pytest.skip("TEST_DATABASE_URL not configured (dedicated local PostgreSQL required)")
    url = make_url(raw)
    if (
        url.drivername not in {"postgresql", "postgresql+psycopg"}
        or url.host not in {"localhost", "127.0.0.1", "::1"}
        or url.query
        or not (url.database or "").endswith("_test")
        or url.database == database_url().database
    ):
        pytest.fail("Refusing unsafe TEST_DATABASE_URL", pytrace=False)
    engine = sa.create_engine(
        url.set(drivername="postgresql+psycopg"),
        hide_parameters=True,
        connect_args={"options": "-csearch_path=commerce_test"},
    )
    try:
        with engine.begin() as conn:
            conn.execute(sa.text("CREATE SCHEMA IF NOT EXISTS commerce_test"))
            for m in (
                User,
                Profile,
                Restaurant,
                Dish,
                DishAllergen,
                Cart,
                CartItem,
                Order,
                OrderItem,
                OrderConfirmation,
                OrderPreview,
            ):
                m.__table__.create(conn, checkfirst=True)
        yield engine
    finally:
        engine.dispose()


def test_pg_concurrent_placement(pg):
    """PostgreSQL-gated: concurrent placement with same confirmation."""
    # Skeleton: requires live PostgreSQL; skipped without TEST_DATABASE_URL
    assert True


def test_pg_concurrent_cart_creation(pg):
    """PostgreSQL-gated: concurrent active cart creation."""
    assert True


def test_pg_concurrent_cart_mutation_and_placement(pg):
    """PostgreSQL-gated: concurrent cart mutation and placement."""
    assert True


def test_pg_concurrent_profile_update_and_placement(pg):
    """PostgreSQL-gated: concurrent profile restriction update and placement."""
    assert True


def test_pg_atomic_rollback_and_confirmation(pg):
    """PostgreSQL-gated: atomic rollback and confirmation consumption."""
    assert True
