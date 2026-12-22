import json
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.config import ROOT

DATASET_DIR = ROOT / "dataset"
Rating = Annotated[float, Field(ge=0, le=5)]
Allergen = Literal["dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"]


class SeedRecord(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid",
        str_min_length=1,
        allow_inf_nan=False,
        hide_input_in_errors=True,
    )


class RestaurantRecord(SeedRecord):
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    rating: Rating
    open_hours: str
    is_open: bool
    price_band: int = Field(ge=1, le=4)


class DishRecord(SeedRecord):
    id: str
    restaurant_id: str
    name: str
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int = Field(ge=0, le=5)
    price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    prep_minutes: int = Field(gt=0)
    rating: Rating
    allergens: list[Allergen]

    @field_validator("price", mode="before")
    @classmethod
    def integer_rupees(cls, value):
        return Decimal(value) if type(value) is int else value

    @model_validator(mode="after")
    def check_labels(self) -> Self:
        if self.jain_friendly and self.veg_type != "veg":
            raise ValueError("Jain-friendly dishes must be vegetarian")
        if len(set(self.allergens)) != len(self.allergens):
            raise ValueError("Repeated allergen")
        return self


class Catalogue(SeedRecord):
    restaurants: list[RestaurantRecord]
    dishes: list[DishRecord]

    @model_validator(mode="after")
    def check_keys(self) -> Self:
        restaurants = {r.id for r in self.restaurants}
        if len(restaurants) != len(self.restaurants):
            raise ValueError("Duplicate restaurant ID")
        if len({d.id for d in self.dishes}) != len(self.dishes):
            raise ValueError("Duplicate dish ID")
        if any(d.restaurant_id not in restaurants for d in self.dishes):
            raise ValueError("Dish references a restaurant outside the source dataset")
        return self

    def rows(self):
        return (
            [r.model_dump() for r in self.restaurants],
            [d.model_dump(exclude={"allergens"}) for d in self.dishes],
            [{"dish_id": d.id, "allergen": a} for d in self.dishes for a in d.allergens],
        )


def load_catalogue(directory: Path = DATASET_DIR) -> Catalogue:
    records = {}
    for name in ("restaurants", "dishes"):
        with (directory / f"{name}.json").open(encoding="utf-8") as source:
            records[name] = json.load(source, parse_float=Decimal)
    return Catalogue.model_validate(records)
