import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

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
        db.add(
            Dish(
                id="D2",
                restaurant_id="R1",
                name="Egg",
                veg_type="egg",
                jain_friendly=False,
                price=120,
                prep_minutes=12,
                rating=5,
                spice_level=2,
            )
        )
        db.add(
            Dish(
                id="D3",
                restaurant_id="R2",
                name="OtherDish",
                veg_type="veg",
                jain_friendly=False,
                price=90,
                prep_minutes=8,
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


# ---------- Cart tests ----------


def test_empty_cart(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    r = c.get("/api/cart", headers=h)
    assert r.status_code == 200
    assert r.json()["items"] == []
    assert r.json()["cart_id"] is not None


def test_add_valid_dish(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    r = c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 2})
    assert r.status_code == 201
    assert r.json()["items"][0]["dish_id"] == "D1"
    assert r.json()["items"][0]["quantity"] == 2
    assert r.json()["subtotal"] == "200.00"


def test_add_same_dish_twice(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 2})
    r = c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 3})
    assert r.status_code == 201
    assert r.json()["items"][0]["quantity"] == 3


def test_update_quantity(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    add = c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 2}).json()
    item_id = add["items"][0]["item_id"]
    r = c.patch(f"/api/cart/items/{item_id}", headers=h, json={"quantity": 5})
    assert r.status_code == 200
    assert r.json()["items"][0]["quantity"] == 5


def test_remove_item(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    add = c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 2}).json()
    item_id = add["items"][0]["item_id"]
    r = c.delete(f"/api/cart/items/{item_id}", headers=h)
    assert r.status_code == 200
    assert r.json()["items"] == []


def test_clear_cart(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 2})
    r = c.delete("/api/cart", headers=h)
    assert r.status_code == 200
    assert r.json()["items"] == []


def test_reject_nonexistent_dish(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    r = c.post("/api/cart/items", headers=h, json={"dish_id": "NOPE", "quantity": 1})
    assert r.status_code == 404


def test_reject_invalid_quantities(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    for q in [0, -1, 1.5, True, 51]:
        r = c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": q})
        assert r.status_code in (400, 422), f"quantity={q} got {r.status_code}"


def test_reject_dietary_violation(client):
    c, engine, _ = client
    token = c.post(
        "/api/eval/token", json={"city": "Pune", "diet": "jain", "allergens": [], "budget": 500}
    ).json()["token"]
    # seed
    with Session(engine) as db:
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
    h = bearer(token)
    r = c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 1})
    assert r.status_code in (409, 422)


def test_reject_allergen_conflict(client):
    c, engine, _ = client
    token = c.post(
        "/api/eval/token", json={"city": "Pune", "diet": "veg", "allergens": ["soy"], "budget": 500}
    ).json()["token"]
    with Session(engine) as db:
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
    h = bearer(token)
    r = c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 1})
    assert r.status_code in (409, 422)


def test_reject_closed_restaurant(client):
    c, engine, _ = client
    token = seed(c, engine)
    # make restaurant closed
    with Session(engine) as db:
        r = db.get(Restaurant, "R1")
        r.is_open = False
        db.commit()
    h = bearer(token)
    # cart already has item from previous? no. Try add
    r = c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 1})
    assert r.status_code in (409, 422)


def test_reject_cross_city(client):
    c, engine, _ = client
    token = c.post(
        "/api/eval/token", json={"city": "Delhi", "diet": "veg", "allergens": [], "budget": 500}
    ).json()["token"]
    with Session(engine) as db:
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
    h = bearer(token)
    r = c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 1})
    assert r.status_code in (409, 422)


def test_reject_mixed_restaurant(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 1})
    r = c.post("/api/cart/items", headers=h, json={"dish_id": "D3", "quantity": 1})
    assert r.status_code == 409


def test_cross_user_item_access(client):
    c, engine, _ = client
    token1 = seed(c, engine)
    token2 = c.post(
        "/api/eval/token", json={"city": "Pune", "diet": "veg", "allergens": [], "budget": 500}
    ).json()["token"]
    h1 = bearer(token1)
    h2 = bearer(token2)
    add = c.post("/api/cart/items", headers=h1, json={"dish_id": "D1", "quantity": 1}).json()
    item_id = add["items"][0]["item_id"]
    # user2 tries to update user1's item
    r = c.patch(f"/api/cart/items/{item_id}", headers=h2, json={"quantity": 5})
    assert r.status_code == 404


def test_cart_version_increments(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    r1 = c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 1}).json()
    v1 = r1["version"]
    item_id = r1["items"][0]["item_id"]
    r2 = c.patch(f"/api/cart/items/{item_id}", headers=h, json={"quantity": 2}).json()
    assert r2["version"] > v1


# ---------- Budget tests ----------


def test_hard_budget_blocks(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 2})
    c.put("/api/cart/budget", headers=h, json={"hard_budget": "150.00"})
    r = c.post("/api/orders/preview", headers=h)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "BUDGET_EXCEEDED"


def test_hard_budget_rejects_item_addition_and_quantity_increase(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    assert c.put("/api/cart/budget", headers=h, json={"hard_budget": "150.00"}).status_code == 200
    added = c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 1})
    assert added.status_code == 201
    item_id = added.json()["items"][0]["item_id"]
    rejected_add = c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 2})
    rejected_update = c.patch(f"/api/cart/items/{item_id}", headers=h, json={"quantity": 2})
    assert rejected_add.status_code == rejected_update.status_code == 422
    assert rejected_add.json()["error"]["code"] == "BUDGET_EXCEEDED"
    assert c.get("/api/cart", headers=h).json()["items"][0]["quantity"] == 1


def test_budget_reduction_preserves_items_and_marks_cart_over_budget(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 2})
    reduced = c.put("/api/cart/budget", headers=h, json={"hard_budget": "150.00"})
    assert reduced.status_code == 200
    body = reduced.json()
    assert body["items"][0]["quantity"] == 2
    assert body["warnings"] and "exceeds the hard budget" in body["warnings"][0]


def test_hard_budget_exact_equality(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 2})
    c.put("/api/cart/budget", headers=h, json={"hard_budget": "200.00"})
    r = c.post("/api/orders/preview", headers=h)
    assert r.status_code == 200


def test_hard_budget_persists(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 1})
    c.put("/api/cart/budget", headers=h, json={"hard_budget": "150.00"})
    r = c.get("/api/cart", headers=h)
    assert r.json()["hard_budget"] == "150.00"


def test_remove_hard_budget(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 1})
    c.put("/api/cart/budget", headers=h, json={"hard_budget": "150.00"})
    c.put("/api/cart/budget", headers=h, json={"hard_budget": None})
    r = c.get("/api/cart", headers=h)
    assert r.json()["hard_budget"] is None


def test_invalid_budget_rejected(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 1})
    r = c.put("/api/cart/budget", headers=h, json={"hard_budget": "NaN"})
    assert r.status_code == 422


# ---------- Preview tests ----------


def test_preview_success(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 2})
    r = c.post("/api/orders/preview", headers=h)
    assert r.status_code == 200
    assert r.json()["total"] == "200.00"
    assert r.json()["items"][0]["unit_price"] == "100.00"


def test_preview_empty_cart(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    r = c.post("/api/orders/preview", headers=h)
    assert r.status_code == 409


def test_preview_does_not_create_order(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 1})
    c.post("/api/orders/preview", headers=h)
    r = c.get("/api/orders", headers=h)
    assert r.json()["total"] == 0


def test_preview_after_cart_mutation_sequence(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    added = c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 3})
    item_id = added.json()["items"][0]["item_id"]

    rejected = c.patch(f"/api/cart/items/{item_id}", headers=h, json={"quantity": 0})
    assert rejected.status_code == 422
    assert c.patch(f"/api/cart/items/{item_id}", headers=h, json={"quantity": 2}).status_code == 200
    assert c.delete(f"/api/cart/items/{item_id}", headers=h).status_code == 200
    assert c.put("/api/cart/budget", headers=h, json={"hard_budget": "500.00"}).status_code == 200
    readded = c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 1})
    assert readded.status_code == 201

    preview = c.post("/api/orders/preview", headers=h)
    assert preview.status_code == 200
    assert preview.json()["total"] == "100.00"
    with Session(engine) as db:
        assert db.scalar(sa.select(sa.func.count()).select_from(OrderPreview)) == 1


def test_repeated_preview_creation_is_safe(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 1})
    first = c.post("/api/orders/preview", headers=h)
    second = c.post("/api/orders/preview", headers=h)
    assert first.status_code == second.status_code == 200
    assert first.json()["preview_id"] != second.json()["preview_id"]
    with Session(engine) as db:
        assert db.scalar(sa.select(sa.func.count()).select_from(OrderPreview)) == 2


def test_rejected_preview_does_not_change_state(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    cart_response = c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 2})
    cart_id = cart_response.json()["cart_id"]
    version = cart_response.json()["version"]
    c.put("/api/cart/budget", headers=h, json={"hard_budget": "150.00"})
    rejected = c.post("/api/orders/preview", headers=h)
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "BUDGET_EXCEEDED"
    cart = c.get("/api/cart", headers=h).json()
    assert cart["cart_id"] == cart_id and cart["version"] > version
    assert cart["items"][0]["quantity"] == 2
    with Session(engine) as db:
        assert db.scalar(sa.select(sa.func.count()).select_from(OrderPreview)) == 0


# ---------- Confirmation & placement tests ----------


def _setup_order(c, engine, qty=2, hard_budget=None):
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
    return token, h, prev, conf


def test_place_without_confirmation(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 1})
    r = c.post("/api/orders", headers=h, json={"confirmation_token": str(uuid4())})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "CONFIRMATION_NOT_FOUND"


def test_confirmed_false_rejected(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 1})
    prev = c.post("/api/orders/preview", headers=h).json()
    r = c.post(
        "/api/orders/confirm",
        headers=h,
        json={"preview_id": prev["preview_id"], "stage": "ordinary", "confirmed": False},
    )
    assert r.status_code == 409


def test_invalid_confirmation_stage_error_code(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 1})
    preview = c.post("/api/orders/preview", headers=h).json()
    response = c.post(
        "/api/orders/confirm",
        headers=h,
        json={"preview_id": preview["preview_id"], "stage": "invalid", "confirmed": True},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_stage"


def test_expired_confirmation_error_code(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 1})
    preview = c.post("/api/orders/preview", headers=h).json()
    confirmation = c.post(
        "/api/orders/confirm",
        headers=h,
        json={"preview_id": preview["preview_id"], "stage": "ordinary", "confirmed": True},
    ).json()
    confirmation_id = UUID(confirmation["confirmation_token"])
    with Session(engine) as db:
        db.get(OrderConfirmation, confirmation_id).expires_at = datetime.now(UTC) - timedelta(
            minutes=1
        )
        db.commit()
    response = c.post("/api/orders", headers=h, json={"confirmation_token": str(confirmation_id)})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CONFIRMATION_EXPIRED"


def test_ordinary_order_success(client):
    c, engine, _ = client
    token, h, prev, conf = _setup_order(c, engine, qty=2)
    assert conf["confirmation_token"] is not None
    r = c.post("/api/orders", headers=h, json={"confirmation_token": conf["confirmation_token"]})
    assert r.status_code == 201
    assert r.json()["total"] == "200.00"
    assert r.json()["status"] == "PLACED"
    assert len(r.json()["items"]) == 1
    assert r.json()["items"][0]["unit_price_snapshot"] == "100.00"


def test_confirmation_consumed(client):
    c, engine, _ = client
    token, h, prev, conf = _setup_order(c, engine, qty=2)
    c.post("/api/orders", headers=h, json={"confirmation_token": conf["confirmation_token"]})
    # replay
    r = c.post("/api/orders", headers=h, json={"confirmation_token": conf["confirmation_token"]})
    assert r.status_code == 409


def test_replay_prevention(client):
    c, engine, _ = client
    token, h, prev, conf = _setup_order(c, engine, qty=2)
    c.post("/api/orders", headers=h, json={"confirmation_token": conf["confirmation_token"]})
    r = c.post("/api/orders", headers=h, json={"confirmation_token": conf["confirmation_token"]})
    assert r.status_code in (404, 409)


def test_cart_lifecycle_after_placement(client):
    c, engine, _ = client
    token, h, prev, conf = _setup_order(c, engine, qty=2)
    c.post("/api/orders", headers=h, json={"confirmation_token": conf["confirmation_token"]})
    r = c.get("/api/cart", headers=h)
    # cart should be ordered (new active cart created or empty)
    assert r.status_code == 200


def test_order_history_and_details(client):
    c, engine, _ = client
    token, h, prev, conf = _setup_order(c, engine, qty=2)
    order = c.post(
        "/api/orders", headers=h, json={"confirmation_token": conf["confirmation_token"]}
    ).json()
    r = c.get("/api/orders", headers=h)
    assert r.json()["total"] == 1
    r2 = c.get(f"/api/orders/{order['order_id']}", headers=h)
    assert r2.status_code == 200
    assert r2.json()["order_id"] == order["order_id"]


def test_cross_user_order_access(client):
    c, engine, _ = client
    token1, h1, prev, conf = _setup_order(c, engine, qty=2)
    order = c.post(
        "/api/orders", headers=h1, json={"confirmation_token": conf["confirmation_token"]}
    ).json()
    token2 = c.post(
        "/api/eval/token", json={"city": "Pune", "diet": "veg", "allergens": [], "budget": 500}
    ).json()["token"]
    h2 = bearer(token2)
    r = c.get(f"/api/orders/{order['order_id']}", headers=h2)
    assert r.status_code == 404


def test_immutable_prices(client):
    c, engine, _ = client
    token, h, prev, conf = _setup_order(c, engine, qty=2)
    order = c.post(
        "/api/orders", headers=h, json={"confirmation_token": conf["confirmation_token"]}
    ).json()
    # update dish price
    with Session(engine) as db:
        d = db.get(Dish, "D1")
        d.price = 999
        db.commit()
    r = c.get(f"/api/orders/{order['order_id']}", headers=h)
    assert r.json()["items"][0]["unit_price_snapshot"] == "100.00"


# ---------- High-value tests ----------


def test_high_value_flow(client):
    c, engine, _ = client
    # price 100 * 21 = 2100 > 2000
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 21})
    prev = c.post("/api/orders/preview", headers=h).json()
    assert "high_value" in prev["required_confirmation_stages"]
    # ordinary confirmation should not issue token
    conf1 = c.post(
        "/api/orders/confirm",
        headers=h,
        json={"preview_id": prev["preview_id"], "stage": "ordinary", "confirmed": True},
    ).json()
    assert conf1["confirmation_token"] is None
    assert conf1["next_stage"] == "high_value"
    # high_value confirmation
    conf2 = c.post(
        "/api/orders/confirm",
        headers=h,
        json={"preview_id": prev["preview_id"], "stage": "high_value", "confirmed": True},
    ).json()
    assert conf2["confirmation_token"] is not None
    r = c.post("/api/orders", headers=h, json={"confirmation_token": conf2["confirmation_token"]})
    assert r.status_code == 201
    assert r.json()["total"] == "2100.00"


def test_high_value_bypass_ordinary(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 21})
    prev = c.post("/api/orders/preview", headers=h).json()
    # try high_value without ordinary
    r = c.post(
        "/api/orders/confirm",
        headers=h,
        json={"preview_id": prev["preview_id"], "stage": "high_value", "confirmed": True},
    )
    assert r.status_code == 409


def test_boundary_2000(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    # 20 * 100 = 2000 exactly
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 20})
    prev = c.post("/api/orders/preview", headers=h).json()
    assert prev["required_confirmation_stages"] == ["ordinary"]


def test_boundary_2000_01(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    # 1999.99? price is 100, can't do 1999.99. Use 21 qty = 2100 > 2000
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 21})
    prev = c.post("/api/orders/preview", headers=h).json()
    assert "high_value" in prev["required_confirmation_stages"]


# ---------- Replay / mutation after confirmation ----------


def test_cart_mutation_after_confirmation(client):
    c, engine, _ = client
    token, h, prev, conf = _setup_order(c, engine, qty=2)
    # mutate cart
    item_id = c.get("/api/cart", headers=h).json()["items"][0]["item_id"]
    c.patch(f"/api/cart/items/{item_id}", headers=h, json={"quantity": 3})
    # placement should fail
    r = c.post("/api/orders", headers=h, json={"confirmation_token": conf["confirmation_token"]})
    assert r.status_code == 409


def test_profile_mutation_after_confirmation(client):
    c, engine, _ = client
    token, h, prev, conf = _setup_order(c, engine, qty=2)
    c.patch("/api/profile", headers=h, json={"default_budget": 100})
    # placement might still succeed (budget not in snapshot hash? actually default_budget not in hash)
    # but profile city change would invalidate. Test city change.
    c.patch("/api/profile", headers=h, json={"city": "Delhi"})
    r = c.post("/api/orders", headers=h, json={"confirmation_token": conf["confirmation_token"]})
    assert r.status_code in (404, 409, 422)


def test_repeated_confirmation_dedup(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 2})
    prev = c.post("/api/orders/preview", headers=h).json()
    conf1 = c.post(
        "/api/orders/confirm",
        headers=h,
        json={"preview_id": prev["preview_id"], "stage": "ordinary", "confirmed": True},
    ).json()
    conf2 = c.post(
        "/api/orders/confirm",
        headers=h,
        json={"preview_id": prev["preview_id"], "stage": "ordinary", "confirmed": True},
    ).json()
    assert conf1["confirmation_token"] == conf2["confirmation_token"]


# ---------- Strict coercion tests ----------


def test_boolean_quantity_rejected(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    r = c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": True})
    assert r.status_code == 422


def test_fractional_quantity_rejected(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    r = c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 1.5})
    assert r.status_code == 422


def test_confirmed_strict_boolean(client):
    c, engine, _ = client
    token = seed(c, engine)
    h = bearer(token)
    c.post("/api/cart/items", headers=h, json={"dish_id": "D1", "quantity": 1})
    prev = c.post("/api/orders/preview", headers=h).json()
    r = c.post(
        "/api/orders/confirm",
        headers=h,
        json={"preview_id": prev["preview_id"], "stage": "ordinary", "confirmed": 1},
    )
    assert r.status_code == 422
