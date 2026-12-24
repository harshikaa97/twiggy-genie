from app.repositories import discovery as repo
from app.schemas.discovery import (
    DishDetails,
    MenuFilters,
    Page,
    RestaurantDetails,
    RestaurantFilters,
)
from app.services.delivery import journey


def route(profile, restaurant, settings):
    if profile.latitude is None or profile.longitude is None:
        return None
    return journey(
        (profile.latitude, profile.longitude),
        (restaurant["lat"], restaurant["lng"]),
        settings.delivery_road_factor,
        settings.delivery_speed_kmph,
    )


def restaurants(db, profile, settings, filters: RestaurantFilters, restaurant_id=None):
    candidates = []
    for row in repo.search_restaurants(db, profile, filters, restaurant_id):
        trip = route(profile, row, settings)
        estimate = trip.estimate(row["fastest"]) if trip and row["is_open"] else None
        if filters.max_distance_km is not None and (
            trip is None or trip.road_km > filters.max_distance_km
        ):
            continue
        if filters.max_eta_minutes is not None and (
            estimate is None or estimate.total_minutes > filters.max_eta_minutes
        ):
            continue
        key = {
            "name": row["name"].casefold(),
            "rating": -row["rating"],
            "eta": estimate.total_minutes if estimate else float("inf"),
            "distance": trip.road_km if trip else float("inf"),
        }[filters.sort]
        candidates.append(
            (key, row["id"], RestaurantDetails(**row, minimum_delivery_estimate=estimate))
        )
    candidates.sort(key=lambda entry: entry[:2])
    start = (filters.page - 1) * filters.page_size
    return Page(
        items=[entry[2] for entry in candidates[start : start + filters.page_size]],
        total=len(candidates),
        page=filters.page,
        page_size=filters.page_size,
    )


def dish_details(dish, tokens, trip):
    return DishDetails(
        **{
            field: getattr(dish, field)
            for field in DishDetails.model_fields
            if field not in {"allergens", "delivery_estimate"}
        },
        allergens=tokens,
        delivery_estimate=trip.estimate(dish.prep_minutes) if trip else None,
    )


def menu(db, profile, settings, restaurant_id, filters: MenuFilters):
    restaurant = repo.get_restaurant(db, profile, restaurant_id)
    if restaurant is None:
        return None
    trip = route(profile, restaurant, settings)
    too_far = filters.max_distance_km is not None and (
        not trip or trip.road_km > filters.max_distance_km
    )
    if not restaurant["is_open"]:
        trip = None
    rows, total = [], 0
    if not too_far and (filters.max_eta_minutes is None or trip):
        max_prep = (
            filters.max_eta_minutes - trip.travel_minutes
            if filters.max_eta_minutes is not None
            else None
        )
        rows, total = repo.menu(db, profile, restaurant_id, filters, max_prep)
    tokens = repo.allergens_for(db, rows)
    return Page(
        items=[dish_details(d, tokens[d.id], trip) for d in rows],
        total=total,
        page=filters.page,
        page_size=filters.page_size,
    )


def dish(db, profile, settings, dish_id):
    item = repo.get_dish(db, profile, dish_id)
    if item is None:
        return None
    restaurant = repo.get_restaurant(db, profile, item.restaurant_id)
    trip = route(profile, restaurant, settings) if restaurant["is_open"] else None
    return dish_details(item, repo.allergens_for(db, [item])[item.id], trip)
