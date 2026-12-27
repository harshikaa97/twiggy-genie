from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.schemas.auth import Allergens, Budget, DietValue
from app.schemas.catalogue import Allergen, Rating

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class Filters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    q: Text | None = None
    min_dish_rating: Rating | None = None
    max_price: Budget | None = None
    max_prep_minutes: int | None = Field(None, ge=0)
    max_eta_minutes: int | None = Field(None, ge=0)
    max_distance_km: float | None = Field(None, ge=0)
    diet: DietValue | None = None
    jain_friendly: bool = False
    excluded_allergens: Allergens = Field(default_factory=list)
    page: int = Field(1, ge=1, le=1000000)
    page_size: int = Field(20, ge=1, le=100)


class RestaurantFilters(Filters):
    cuisine: Text | None = None
    min_restaurant_rating: Rating | None = None
    is_open: bool | None = None
    sort: Literal["rating", "name", "eta", "distance"] = "rating"


class MenuFilters(Filters):
    sort: Literal["rating", "name", "price", "prep", "eta"] = "rating"


class DeliveryEstimate(BaseModel):
    straight_line_km: float
    road_distance_km: float
    prep_minutes: int
    travel_minutes: int
    total_minutes: int


class RestaurantSummary(BaseModel):
    id: str
    name: str
    cuisine: str
    city: str
    rating: float
    is_open: bool
    minimum_delivery_estimate: DeliveryEstimate | None


class RestaurantDetails(RestaurantSummary):
    open_hours: str
    price_band: int


class DishSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    restaurant_id: str
    name: str
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    price: Decimal
    rating: float
    prep_minutes: int
    allergens: list[Allergen]
    delivery_estimate: DeliveryEstimate | None


class DishDetails(DishSummary):
    spice_level: int


class Page[T](BaseModel):
    items: list[T]
    total: int
    page: int
    page_size: int
