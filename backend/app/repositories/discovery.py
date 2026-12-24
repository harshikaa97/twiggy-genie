from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.guardrails.allergens import sql_allergen_conditions
from app.guardrails.dietary import sql_profile_diet_conditions
from app.models import Dish, DishAllergen, Profile, Restaurant
from app.schemas.discovery import Filters, MenuFilters, RestaurantFilters

RESTAURANT_FIELDS = (
    Restaurant.id,
    Restaurant.name,
    Restaurant.city,
    Restaurant.cuisine,
    Restaurant.rating,
    Restaurant.is_open,
    Restaurant.lat,
    Restaurant.lng,
    Restaurant.open_hours,
    Restaurant.price_band,
)


def dish_conditions(profile: Profile, filters: Filters):
    conditions = sql_profile_diet_conditions(
        profile.diet, filters.diet, request_jain_only=filters.jain_friendly
    )
    conditions.extend(sql_allergen_conditions(profile.allergens, filters.excluded_allergens))
    if filters.max_price is not None:
        conditions.append(Dish.price <= filters.max_price)
    if filters.max_prep_minutes is not None:
        conditions.append(Dish.prep_minutes <= filters.max_prep_minutes)
    if filters.min_dish_rating is not None:
        conditions.append(Dish.rating >= filters.min_dish_rating)
    return conditions


def search_restaurants(
    db: Session, profile: Profile, filters: RestaurantFilters, restaurant_id: str | None = None
):
    query = (
        select(*RESTAURANT_FIELDS, func.min(Dish.prep_minutes).label("fastest"))
        .join(Dish, Dish.restaurant_id == Restaurant.id)
        .where(Restaurant.city == profile.city, *dish_conditions(profile, filters))
    )
    if restaurant_id is not None:
        query = query.where(Restaurant.id == restaurant_id)
    if filters.cuisine:
        query = query.where(func.lower(Restaurant.cuisine) == filters.cuisine.lower())
    if filters.is_open is not None:
        query = query.where(Restaurant.is_open == filters.is_open)
    if filters.min_restaurant_rating is not None:
        query = query.where(Restaurant.rating >= filters.min_restaurant_rating)
    if filters.q:
        query = query.where(
            or_(
                *(
                    col.icontains(filters.q, autoescape=True)
                    for col in (Restaurant.name, Restaurant.cuisine, Dish.name)
                )
            )
        )
    return db.execute(query.group_by(*RESTAURANT_FIELDS).order_by(Restaurant.id)).mappings()


def get_restaurant(db, profile, restaurant_id):
    return (
        db.execute(
            select(*RESTAURANT_FIELDS).where(
                Restaurant.id == restaurant_id,
                Restaurant.city == profile.city,
                select(Dish.id)
                .where(
                    Dish.restaurant_id == Restaurant.id,
                    *dish_conditions(profile, MenuFilters()),
                )
                .exists(),
            )
        )
        .mappings()
        .one_or_none()
    )


def get_dish(db, profile, dish_id):
    return db.scalar(
        select(Dish)
        .join(Restaurant, Restaurant.id == Dish.restaurant_id)
        .where(
            Restaurant.city == profile.city,
            Dish.id == dish_id,
            *dish_conditions(profile, MenuFilters()),
        )
    )


def menu(db, profile, restaurant_id, filters: MenuFilters, max_prep: int | None):
    conditions = [Dish.restaurant_id == restaurant_id, *dish_conditions(profile, filters)]
    if filters.q:
        conditions.append(Dish.name.icontains(filters.q, autoescape=True))
    if max_prep is not None:
        conditions.append(Dish.prep_minutes <= max_prep)
    sort = {
        "rating": Dish.rating.desc(),
        "name": func.lower(Dish.name),
        "price": Dish.price,
        "prep": Dish.prep_minutes,
        "eta": Dish.prep_minutes,
    }[filters.sort]
    count = db.scalar(select(func.count()).select_from(Dish).where(*conditions))
    rows = db.scalars(
        select(Dish)
        .where(*conditions)
        .order_by(sort, Dish.id)
        .offset((filters.page - 1) * filters.page_size)
        .limit(filters.page_size)
    ).all()
    return rows, count


def allergens_for(db, dishes):
    result = {dish.id: [] for dish in dishes}
    if result:
        for dish_id, token in db.execute(
            select(DishAllergen.dish_id, DishAllergen.allergen)
            .where(DishAllergen.dish_id.in_(result))
            .order_by(DishAllergen.allergen)
        ):
            result[dish_id].append(token)
    return result
