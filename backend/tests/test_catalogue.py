import json

import pytest
import sqlalchemy as sa
from pydantic import ValidationError

from app.models import Dish, DishAllergen, Restaurant
from app.schemas.catalogue import DATASET_DIR, Catalogue, load_catalogue
from scripts import seed_catalogue
from scripts.verify_catalogue import compare


@pytest.fixture
def records():
    return {
        "restaurants": [
            dict(
                id="R1",
                name="Restaurant",
                city="Pune",
                cuisine="Healthy",
                description="inert text",
                lat=18,
                lng=73,
                rating=4,
                open_hours="10:00-23:00",
                is_open=False,
                price_band=2,
            )
        ],
        "dishes": [
            dict(
                id="D1",
                restaurant_id="R1",
                name="Dish",
                veg_type="veg",
                jain_friendly=True,
                spice_level=0,
                price=100,
                prep_minutes=10,
                rating=4,
                allergens=["soy"],
            )
        ],
    }


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("restaurant_id", "absent"),
        ("veg_type", "vegan"),
        ("veg_type", "egg"),
        ("spice_level", 6),
        ("price", -1),
        ("allergens", ["nuts"]),
        ("allergens", None),
        ("allergens", ["egg", "egg"]),
        ("prep_minutes", 0),
        ("rating", 6),
        ("jain_friendly", "true"),
    ],
)
def test_invalid_dish(records, field, value):
    records["dishes"][0][field] = value
    with pytest.raises(ValidationError):
        Catalogue.model_validate(records)


@pytest.mark.parametrize("collection", ["restaurants", "dishes"])
def test_duplicate_ids(records, collection):
    records[collection] *= 2
    with pytest.raises(ValidationError):
        Catalogue.model_validate(records)


@pytest.mark.parametrize(("collection", "field"), [("dishes", "allergens"), ("restaurants", "id")])
def test_required(records, collection, field):
    del records[collection][0][field]
    with pytest.raises(ValidationError):
        Catalogue.model_validate(records)


def test_coordinates(records):
    records["restaurants"][0]["lat"] = 91
    with pytest.raises(ValidationError):
        Catalogue.model_validate(records)


def test_dry_run(records, tmp_path, monkeypatch):
    records["dishes"][0]["allergens"] = []
    for name, rows in records.items():
        (tmp_path / f"{name}.json").write_text(json.dumps(rows), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert DATASET_DIR.is_absolute() and DATASET_DIR.name == "dataset"
    assert load_catalogue(tmp_path).dishes[0].allergens == []
    monkeypatch.setattr(seed_catalogue, "get_engine", lambda: pytest.fail("Unexpected DB access"))
    assert seed_catalogue.main(["--dry-run", "--dataset-dir", str(tmp_path)]) == 0


def test_transaction_and_reconciliation(records):
    # Dedicated transient database; never construct an engine from application settings.
    engine = sa.create_engine("sqlite://")
    tables = [model.__table__ for model in (Restaurant, Dish, DishAllergen)]
    for table in tables:
        table.create(engine)

    def snapshot():
        with engine.connect() as conn:
            return [conn.execute(sa.select(t)).mappings().all() for t in tables]

    original = Catalogue.model_validate(records)
    seed_catalogue.seed(engine, original)
    seed_catalogue.seed(engine, original)
    assert not any(any(fields.values()) for fields in compare(original.rows(), snapshot()).values())

    records["restaurants"][0]["name"] = "Changed"
    records["dishes"][0]["allergens"] = ["egg"]
    updated = Catalogue.model_validate(records)

    def fail_last_write(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO dish_allergens"):
            raise RuntimeError("simulated failure")

    sa.event.listen(engine, "before_cursor_execute", fail_last_write)
    with pytest.raises(RuntimeError):
        seed_catalogue.seed(engine, updated)
    assert snapshot() == list(original.rows())
    sa.event.remove(engine, "before_cursor_execute", fail_last_write)
    seed_catalogue.seed(engine, updated)
    assert snapshot() == list(updated.rows())
    assert compare(original.rows(), snapshot())["restaurants"]["changed_records"][0]["fields"] == [
        "name"
    ]
