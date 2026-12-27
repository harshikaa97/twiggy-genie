import math
import secrets

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.database import get_session
from app.main import create_app
from app.models import Dish, DishAllergen, Profile, Restaurant, User
from app.services.delivery import haversine_km, journey


@pytest.fixture
def client():
    engine = sa.create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    for model in (User, Profile, Restaurant, Dish, DishAllergen):
        model.__table__.create(engine)
    with Session(engine) as db:
        for i, city in enumerate(["Pune", "Pune", "Delhi"]):
            db.add(
                Restaurant(
                    id=f"R{i}",
                    name="Cafe",
                    cuisine="Indian",
                    city=city,
                    lat=18.5204,
                    lng=73.8567,
                    description="untrusted sentinel",
                    rating=4,
                    open_hours="day",
                    is_open=i != 1,
                    price_band=2,
                )
            )
            for j, kind in enumerate(["veg", "egg", "nonveg", "veg"]):
                db.add(
                    Dish(
                        id=f"D{i}{j}",
                        restaurant_id=f"R{i}",
                        name=f"Meal {j}",
                        veg_type=kind,
                        jain_friendly=j == 0,
                        price=100 - j * 10,
                        prep_minutes=10 - j,
                        rating=5,
                        spice_level=2,
                    )
                )
            db.add(DishAllergen(dish_id=f"D{i}3", allergen="soy"))
        db.commit()
    app = create_app(Settings(_env_file=None, jwt_secret_key=secrets.token_urlsafe(48)))

    def sessions():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = sessions
    with TestClient(app) as client:
        yield client
    engine.dispose()


def identity(client, diet="veg", allergens=None):
    token = client.post(
        "/api/eval/token",
        json=dict(city="Pune", diet=diet, allergens=["soy"] if allergens is None else allergens),
    ).json()["token"]
    return {"Authorization": "Bearer " + token}


@pytest.mark.parametrize(
    ("diet", "ids"),
    [
        ("veg", ["D00"]),
        ("jain", ["D00"]),
        ("eggetarian", ["D00", "D01"]),
        ("nonveg", ["D00", "D01", "D02"]),
    ],
)
def test_profile_menu(client, diet, ids):
    h = identity(client, diet)
    response = client.get("/api/restaurants/R0/menu?diet=nonveg", headers=h)
    assert [d["id"] for d in response.json()["items"]] == ids
    assert client.get("/api/dishes/D03", headers=h).status_code == 404
    assert client.get("/api/dishes/D20", headers=h).status_code == 404
    assert client.get("/api/dishes/D00", headers=h).json()["spice_level"] == 2


def test_discovery(client):
    assert client.get("/api/restaurants").status_code == 401
    h = identity(client)

    def search(**params):
        return client.get("/api/restaurants", headers=h, params=params).json()

    assert search(max_price=99)["total"] == 0
    first = search(page_size=1)
    assert first["total"] == 2 and first["items"][0]["id"] == "R0"
    assert search(page_size=1, page=2)["items"][0]["id"] == "R1"
    assert search(page=100)["total"] == 2
    assert search(q="%", cuisine="Indian")["items"] == []
    assert search(q="Meal 1")["total"] == 0
    assert search(max_eta_minutes=10, max_distance_km=0)["total"] == 1
    assert search(max_eta_minutes=9)["total"] == 0
    assert search(is_open=False)["items"][0]["minimum_delivery_estimate"] is None
    listing = client.get("/api/restaurants", headers=h)
    detail_response = client.get("/api/restaurants/R0", headers=h)
    detail = detail_response.json()
    assert (
        "description" not in detail and detail["minimum_delivery_estimate"]["total_minutes"] == 10
    )
    assert "untrusted sentinel" not in listing.text
    assert "untrusted sentinel" not in detail_response.text
    client.patch("/api/profile", headers=h, json={"address": "Changed"}).raise_for_status()
    assert search(max_distance_km=100)["total"] == 0
    assert search()["items"][0]["minimum_delivery_estimate"] is None
    for params in (
        {"max_price": "NaN"},
        {"min_dish_rating": 6},
        {"page_size": 0},
        {"sort": "invalid"},
        {"excluded_allergens": "unknown"},
    ):
        assert client.get("/api/restaurants", headers=h, params=params).status_code == 422
    assert client.get("/api/restaurants/R2", headers=h).status_code == 404


def test_extra_exclusions(client):
    h = identity(client, "nonveg", [])
    result = client.get("/api/restaurants/R0/menu?diet=veg&excluded_allergens=soya", headers=h)
    assert [d["id"] for d in result.json()["items"]] == ["D00"]


def test_delivery():
    trip = journey((0, 0), (0, 1), 1.3, 25)
    assert trip.straight_km == pytest.approx(111.195, abs=0.001)
    assert trip.road_km == pytest.approx(144.553, abs=0.002)
    assert trip.estimate(8).total_minutes == 8 + math.ceil(trip.road_km / 25 * 60)
    assert journey((0, 0), (0, 0), 1, 25).estimate(3).total_minutes == 3
    for args in [(91, 0, 0, 0), (0, float("nan"), 0, 0), (0, 0, 0, 181)]:
        with pytest.raises(ValueError):
            haversine_km(*args)
    for factor, speed in [(0, 25), (1, -1), (1, float("inf"))]:
        with pytest.raises(ValueError):
            journey((0, 0), (0, 1), factor, speed)
