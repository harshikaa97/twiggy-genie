import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.database import get_session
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
from app.services import order_simulator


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
        db.commit()
    token = client.post(
        "/api/eval/token", json={"city": "Pune", "diet": "veg", "allergens": [], "budget": 500}
    ).json()["token"]
    return token


def _make_order(engine, user_id, placed_at, status="PLACED", total=200):
    with Session(engine) as db:
        if db.get(Restaurant, "R1") is None:
            db.add(
                Restaurant(
                    id="R1",
                    name="Cafe",
                    cuisine="Indian",
                    city="Pune",
                    lat=18.5,
                    lng=73.8,
                    description="d",
                    rating=4,
                    open_hours="day",
                    is_open=True,
                    price_band=2,
                )
            )
        if db.get(Dish, "D1") is None:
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
        db.commit()
        order = Order(
            user_id=user_id,
            restaurant_id="R1",
            cart_id=uuid4(),
            confirmation_id=uuid4(),
            status=status,
            total_amount=total,
            delivery_address="",
            estimated_delivery_minutes=30,
            placed_at=placed_at,
        )
        db.add(order)
        db.commit()
        db.refresh(order)
        return order.id


def test_initial_status(client):
    c, engine, settings = client
    token = seed(c, engine)
    from app.core.security import token_subject

    user_id = token_subject(token, settings)
    placed = datetime.now(UTC)
    _make_order(engine, user_id, placed)
    status = order_simulator.simulate_status(placed_at=placed, now=placed, settings=settings)
    assert status == "PLACED"


def test_every_stage(client):
    c, engine, settings = client
    token = seed(c, engine)
    from app.core.security import token_subject

    token_subject(token, settings)
    placed = datetime.now(UTC)
    iv = settings.order_simulation_interval_seconds
    for i, expected in enumerate(order_simulator.LIFECYCLE_STATUSES):
        now = placed + timedelta(seconds=i * iv)
        assert (
            order_simulator.simulate_status(placed_at=placed, now=now, settings=settings)
            == expected
        )


def test_exact_boundary(client):
    c, engine, settings = client
    placed = datetime.now(UTC)
    iv = settings.order_simulation_interval_seconds
    # just before boundary stays previous
    assert (
        order_simulator.simulate_status(
            placed_at=placed, now=placed + timedelta(seconds=iv - 1), settings=settings
        )
        == "PLACED"
    )
    assert (
        order_simulator.simulate_status(
            placed_at=placed, now=placed + timedelta(seconds=iv), settings=settings
        )
        == "ACCEPTED"
    )


def test_final_delivered(client):
    c, engine, settings = client
    placed = datetime.now(UTC)
    total = 4 * settings.order_simulation_interval_seconds
    assert (
        order_simulator.simulate_status(
            placed_at=placed, now=placed + timedelta(seconds=total), settings=settings
        )
        == "DELIVERED"
    )


def test_terminal_stability(client):
    c, engine, settings = client
    placed = datetime.now(UTC)
    # cancelled stays cancelled
    assert (
        order_simulator.simulate_status(
            placed_at=placed,
            now=placed + timedelta(hours=1),
            current_status="CANCELLED",
            settings=settings,
        )
        == "CANCELLED"
    )
    assert order_simulator.is_terminal("CANCELLED")
    assert order_simulator.is_terminal("DELIVERED")


def test_progression_repeated(client):
    c, engine, settings = client
    placed = datetime.now(UTC)
    now = placed + timedelta(seconds=settings.order_simulation_interval_seconds)
    assert (
        order_simulator.simulate_status(placed_at=placed, now=now, settings=settings) == "ACCEPTED"
    )
    assert (
        order_simulator.simulate_status(placed_at=placed, now=now, settings=settings) == "ACCEPTED"
    )


def test_deterministic_same_timestamp(client):
    c, engine, settings = client
    placed = datetime.now(UTC)
    now = placed + timedelta(seconds=42)
    a = order_simulator.simulate_status(placed_at=placed, now=now, settings=settings)
    b = order_simulator.simulate_status(placed_at=placed, now=now, settings=settings)
    assert a == b


def test_utc_naive_handling(client):
    c, engine, settings = client
    naive_placed = datetime.now()  # naive
    naive_now = naive_placed + timedelta(seconds=settings.order_simulation_interval_seconds)
    # Should not raise
    status = order_simulator.simulate_status(
        placed_at=naive_placed, now=naive_now, settings=settings
    )
    assert status == "ACCEPTED"


def test_invalid_config():
    with pytest.raises((ValueError, Exception)):
        order_simulator.FulfilmentSchedule(placed_to_accepted_seconds=-1)
    with pytest.raises((ValueError, Exception)):
        order_simulator.validate_simulation_config(interval_seconds=0)
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Settings(_env_file=None, order_simulation_interval_seconds=0, jwt_secret_key="x" * 40)


def test_cross_user_tracking(client):
    c, engine, settings = client
    token1 = seed(c, engine)
    token2 = c.post(
        "/api/eval/token", json={"city": "Pune", "diet": "veg", "allergens": [], "budget": 500}
    ).json()["token"]
    from app.core.security import token_subject

    user1 = token_subject(token1, settings)
    placed = datetime.now(UTC)
    order_id = _make_order(engine, user1, placed)
    h2 = bearer(token2)
    r = c.get(f"/api/orders/{order_id}/tracking", headers=h2)
    assert r.status_code == 404


def test_nonexistent_order(client):
    c, engine, settings = client
    token = seed(c, engine)
    h = bearer(token)
    r = c.get(f"/api/orders/{uuid4()}/tracking", headers=h)
    assert r.status_code == 404
    r2 = c.get(f"/api/orders/{uuid4()}", headers=h)
    assert r2.status_code == 404


def test_history_and_detail_integration(client):
    c, engine, settings = client
    token = seed(c, engine)
    h = bearer(token)
    from app.core.security import token_subject

    user_id = token_subject(token, settings)
    placed = datetime.now(UTC) - timedelta(seconds=10 * settings.order_simulation_interval_seconds)
    order_id = _make_order(engine, user_id, placed)
    r = c.get("/api/orders", headers=h)
    assert r.status_code == 200
    assert any(o["order_id"] == str(order_id) for o in r.json()["items"])
    r2 = c.get(f"/api/orders/{order_id}", headers=h)
    assert r2.status_code == 200
    assert r2.json()["status"] == "DELIVERED"


def test_immutable_totals(client):
    c, engine, settings = client
    token = seed(c, engine)
    h = bearer(token)
    from app.core.security import token_subject

    user_id = token_subject(token, settings)
    placed = datetime.now(UTC)
    order_id = _make_order(engine, user_id, placed, total=200)
    with Session(engine) as db:
        o = db.get(Order, order_id)
        assert str(o.total_amount) == "200.00"
    r = c.get(f"/api/orders/{order_id}", headers=h)
    assert r.json()["total"] == "200.00"


def test_restart_service_recreation(client):
    c, engine, settings = client
    token = seed(c, engine)
    from app.core.security import token_subject

    user_id = token_subject(token, settings)
    placed = datetime.now(UTC) - timedelta(seconds=2 * settings.order_simulation_interval_seconds)
    order_id = _make_order(engine, user_id, placed)
    # recreate service usage
    with Session(engine) as db:
        tracking = order_simulator.track_order(
            db, user_id, order_id, now=datetime.now(UTC), settings=settings
        )
        assert tracking["status"] in order_simulator.LIFECYCLE_STATUSES
    # second call same result
    with Session(engine) as db:
        tracking2 = order_simulator.track_order(
            db, user_id, order_id, now=datetime.now(UTC), settings=settings
        )
        assert tracking2["status"] == tracking["status"]


def test_placement_flow_remains(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 2})
    prev = c.post("/api/orders/preview", headers=h).json()
    conf = c.post(
        "/api/orders/confirm",
        headers=h,
        json={"preview_id": prev["preview_id"], "stage": "ordinary", "confirmed": True},
    ).json()
    r = c.post("/api/orders", headers=h, json={"confirmation_token": conf["confirmation_token"]})
    assert r.status_code == 201
    assert r.json()["status"] == "PLACED"
