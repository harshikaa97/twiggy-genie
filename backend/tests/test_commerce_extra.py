import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from fastapi import HTTPException
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.database import database_url, get_session
from app.core.security import token_subject
from app.main import create_app
from app.models import (
    Base,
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
from app.schemas.auth import ProfileUpdate
from app.services import accounts, commerce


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
    application_url = database_url()
    if url.database == application_url.database or raw == os.environ.get("DATABASE_URL"):
        pytest.fail("Refusing unsafe TEST_DATABASE_URL", pytrace=False)
    schema = "commerce_test_" + uuid4().hex
    bootstrap = sa.create_engine(url.set(drivername="postgresql+psycopg"), hide_parameters=True)
    with bootstrap.begin() as conn:
        conn.execute(sa.text(f'CREATE SCHEMA "{schema}"'))
    bootstrap.dispose()
    engine = sa.create_engine(
        url.set(drivername="postgresql+psycopg"),
        hide_parameters=True,
        connect_args={"options": f"-csearch_path={schema}"},
    )
    try:
        with engine.begin() as conn:
            Base.metadata.create_all(conn)
        yield engine
    finally:
        engine.dispose()
        cleanup = sa.create_engine(url.set(drivername="postgresql+psycopg"), hide_parameters=True)
        with cleanup.begin() as conn:
            conn.execute(sa.text(f'DROP SCHEMA "{schema}" CASCADE'))
        cleanup.dispose()


def _pg_seed_order(pg, *, allergens=None):
    suffix = uuid4().hex
    user_id = uuid4()
    restaurant_id = f"R-{suffix}"
    dish_id = f"D-{suffix}"
    with Session(pg) as db:
        db.add(User(id=user_id, email=f"{suffix}@example.com", password_hash="unused"))
        db.flush()
        db.add(
            Profile(
                user_id=user_id,
                name="Postgres test",
                city="Pune",
                address="Test address",
                latitude=18.5204,
                longitude=73.8567,
                diet="veg",
                allergens=list(allergens or []),
                default_budget=500,
            )
        )
        db.add(
            Restaurant(
                id=restaurant_id,
                name="Postgres Cafe",
                cuisine="Indian",
                city="Pune",
                lat=18.5204,
                lng=73.8567,
                description="untrusted test description",
                rating=4,
                open_hours="day",
                is_open=True,
                price_band=2,
            )
        )
        db.flush()
        db.add(
            Dish(
                id=dish_id,
                restaurant_id=restaurant_id,
                name="Postgres Meal",
                veg_type="veg",
                jain_friendly=False,
                price=100,
                prep_minutes=10,
                rating=5,
                spice_level=2,
            )
        )
        db.add(DishAllergen(dish_id=dish_id, allergen="soy"))
        db.commit()

    with Session(pg) as db:
        commerce.add_cart_item(db, user_id, dish_id, 1)
        preview = commerce.create_preview_service(db, user_id)
        confirmation = commerce.confirm_order(db, user_id, preview.preview_id, "ordinary", True)
        return user_id, dish_id, confirmation.confirmation_token


def _pg_seed_user(pg):
    user_id = uuid4()
    with Session(pg) as db:
        db.add(User(id=user_id, email=f"{uuid4().hex}@example.com", password_hash="unused"))
        db.flush()
        db.add(
            Profile(
                user_id=user_id,
                name="Cart test",
                city="Pune",
                address="Test address",
                latitude=18.5204,
                longitude=73.8567,
                diet="veg",
                allergens=[],
                default_budget=500,
            )
        )
        db.commit()
    return user_id


def _parallel(first, second):
    gate = Barrier(2)

    def run(fn):
        try:
            gate.wait(timeout=10)
            return ("ok", fn())
        except HTTPException as exc:
            return ("http", exc.status_code, exc.detail)
        except Exception as exc:
            return ("error", type(exc).__name__, str(exc))

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run, fn) for fn in (first, second)]
        return [future.result(timeout=15) for future in futures]


def test_pg_concurrent_placement(pg):
    """Two sessions cannot place one confirmation twice."""
    user_id, _, confirmation_id = _pg_seed_order(pg)

    def place():
        with Session(pg) as db:
            return commerce.place_order_service(db, user_id, confirmation_id).order_id

    results = _parallel(place, place)
    assert sorted(result[0] for result in results) == ["http", "ok"]
    assert {result[1] for result in results if result[0] == "http"} == {409}

    with Session(pg) as db:
        orders = db.scalars(sa.select(Order).where(Order.user_id == user_id)).all()
        assert len(orders) == 1
        assert (
            len(db.scalars(sa.select(OrderItem).where(OrderItem.order_id == orders[0].id)).all())
            == 1
        )
        assert db.get(OrderConfirmation, confirmation_id).consumed_at is not None


def test_pg_concurrent_cart_creation(pg):
    """Concurrent creators converge on one active-cart unique-index row."""
    user_id = _pg_seed_user(pg)

    def create():
        with Session(pg) as db:
            from app.repositories.cart import get_or_create_active_cart

            cart = get_or_create_active_cart(db, user_id)
            db.commit()
            return cart.id

    results = _parallel(create, create)
    assert all(result[0] == "ok" for result in results), results
    assert results[0][1] == results[1][1]
    with Session(pg) as db:
        assert (
            db.scalar(
                sa.select(sa.func.count())
                .select_from(Cart)
                .where(Cart.user_id == user_id, Cart.status == "active")
            )
            == 1
        )


def test_pg_concurrent_cart_mutation_and_placement(pg):
    """Cart locking serializes mutation against a placement snapshot."""
    user_id, dish_id, confirmation_id = _pg_seed_order(pg)
    with Session(pg) as db:
        item_id = db.scalar(
            sa.select(CartItem.id)
            .join(Cart, Cart.id == CartItem.cart_id)
            .where(Cart.user_id == user_id)
        )

    def mutate():
        with Session(pg) as db:
            return commerce.update_cart_item(db, user_id, item_id, 2).subtotal

    def place():
        with Session(pg) as db:
            return commerce.place_order_service(db, user_id, confirmation_id).order_id

    results = _parallel(mutate, place)
    assert all(result[0] != "error" for result in results), results
    assert {result[0] for result in results} == {"ok", "http"}

    with Session(pg) as db:
        orders = db.scalars(sa.select(Order).where(Order.user_id == user_id)).all()
        if orders:
            assert len(orders) == 1
            item = db.scalars(sa.select(OrderItem).where(OrderItem.order_id == orders[0].id)).one()
            assert item.dish_id == dish_id and item.quantity == 1
        else:
            cart = db.scalars(sa.select(Cart).where(Cart.user_id == user_id)).one()
            assert cart.status == "active"
            assert db.get(OrderConfirmation, confirmation_id).consumed_at is None


def test_pg_concurrent_profile_update_and_placement(pg):
    """A restrictive profile update commits before placement validation."""
    user_id, _, confirmation_id = _pg_seed_order(pg)
    locked = Event()
    committed = Event()

    def restrict_profile():
        with Session(pg) as db:
            locked.set()
            user = db.get(User, user_id)
            accounts.update_profile(db, user, ProfileUpdate(allergens=["soy"]))
            committed.set()

    def place():
        assert locked.wait(timeout=10)
        assert committed.wait(timeout=10)
        with Session(pg) as db:
            try:
                return ("ok", commerce.place_order_service(db, user_id, confirmation_id).order_id)
            except HTTPException as exc:
                db.rollback()
                return ("http", exc.status_code, exc.detail)

    with ThreadPoolExecutor(max_workers=2) as pool:
        update_future = pool.submit(restrict_profile)
        place_future = pool.submit(place)
        update_future.result(timeout=15)
        placement = place_future.result(timeout=15)

    assert placement[0] == "http" and placement[1] == 422
    with Session(pg) as db:
        assert db.get(Profile, user_id).allergens == ["soy"]
        assert (
            db.scalar(sa.select(sa.func.count()).select_from(Order).where(Order.user_id == user_id))
            == 0
        )
        assert db.get(OrderConfirmation, confirmation_id).consumed_at is None


def test_pg_atomic_rollback_and_confirmation(pg):
    """Failure after order insertion rolls back every write and permits one retry."""
    user_id, _, confirmation_id = _pg_seed_order(pg)
    original = commerce.create_order

    def create_then_fail(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("injected PostgreSQL failure")

    commerce.create_order = create_then_fail
    try:
        with Session(pg) as db:
            with pytest.raises(RuntimeError, match="injected PostgreSQL failure"):
                commerce.place_order_service(db, user_id, confirmation_id)
            db.rollback()
    finally:
        commerce.create_order = original

    with Session(pg) as db:
        assert (
            db.scalar(sa.select(sa.func.count()).select_from(Order).where(Order.user_id == user_id))
            == 0
        )
        assert db.scalar(sa.select(sa.func.count()).select_from(OrderItem)) == 0
        assert db.scalars(sa.select(Cart).where(Cart.user_id == user_id)).one().status == "active"
        assert db.get(OrderConfirmation, confirmation_id).consumed_at is None

    with Session(pg) as db:
        assert commerce.place_order_service(db, user_id, confirmation_id).order_id is not None
    with Session(pg) as db:
        assert (
            db.scalar(sa.select(sa.func.count()).select_from(Order).where(Order.user_id == user_id))
            == 1
        )
        assert db.scalar(sa.select(sa.func.count()).select_from(OrderItem)) == 1
        assert db.get(OrderConfirmation, confirmation_id).consumed_at is not None
