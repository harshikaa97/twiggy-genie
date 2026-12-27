from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.accounts import DB, Config, Identity
from app.models import Profile
from app.schemas.discovery import (
    DishDetails,
    DishSummary,
    MenuFilters,
    Page,
    RestaurantDetails,
    RestaurantFilters,
    RestaurantSummary,
)
from app.services import discovery
from app.services.accounts import current_profile

router = APIRouter(prefix="/api")


def profile(db: DB, user: Identity) -> Profile:
    return current_profile(db, user)


CurrentProfile = Annotated[Profile, Depends(profile)]


@router.get("/restaurants", response_model=Page[RestaurantSummary])
def restaurants(
    db: DB,
    profile: CurrentProfile,
    settings: Config,
    filters: Annotated[RestaurantFilters, Query()],
):
    return discovery.restaurants(db, profile, settings, filters)


@router.get("/restaurants/{restaurant_id}", response_model=RestaurantDetails)
def restaurant(restaurant_id: str, db: DB, profile: CurrentProfile, settings: Config):
    result = discovery.restaurants(db, profile, settings, RestaurantFilters(), restaurant_id)
    if not result.items:
        raise HTTPException(404)
    return result.items[0]


@router.get("/restaurants/{restaurant_id}/menu", response_model=Page[DishSummary])
def menu(
    restaurant_id: str,
    db: DB,
    profile: CurrentProfile,
    settings: Config,
    filters: Annotated[MenuFilters, Query()],
):
    result = discovery.menu(db, profile, settings, restaurant_id, filters)
    if result is None:
        raise HTTPException(404)
    return result


@router.get("/dishes/{dish_id}", response_model=DishDetails)
def dish(dish_id: str, db: DB, profile: CurrentProfile, settings: Config):
    result = discovery.dish(db, profile, settings, dish_id)
    if result is None:
        raise HTTPException(404)
    return result
