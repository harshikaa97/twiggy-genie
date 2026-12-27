from app.guardrails.schemas import Violation, ViolationCode, blocking


def restaurant_open_violations(is_open, *, restaurant_id: str | None = None) -> list[Violation]:
    if is_open is True:
        return []
    if is_open is False:
        message = "Restaurant is closed and cannot accept new items or orders."
    else:
        message = "Restaurant availability is missing or invalid; ordering fails closed."
    return [
        blocking(
            ViolationCode.RESTAURANT_CLOSED,
            message,
            entity_type="restaurant",
            entity_id=restaurant_id,
            details={"is_open": is_open if type(is_open) is bool else None},
        )
    ]


def city_violations(
    restaurant_city,
    profile_city,
    *,
    restaurant_id: str | None = None,
) -> list[Violation]:
    if (
        isinstance(restaurant_city, str)
        and restaurant_city
        and isinstance(profile_city, str)
        and profile_city
        and restaurant_city == profile_city
    ):
        return []
    return [
        blocking(
            ViolationCode.CITY_MISMATCH,
            "Restaurant is not in the profile's delivery city.",
            entity_type="restaurant",
            entity_id=restaurant_id,
            details={"field": "city"},
        )
    ]


def dish_restaurant_violations(
    dish_restaurant_id,
    expected_restaurant_id,
    *,
    dish_id: str | None = None,
) -> list[Violation]:
    if (
        isinstance(dish_restaurant_id, str)
        and dish_restaurant_id
        and isinstance(expected_restaurant_id, str)
        and expected_restaurant_id
        and dish_restaurant_id == expected_restaurant_id
    ):
        return []
    return [
        blocking(
            ViolationCode.DISH_RESTAURANT_MISMATCH,
            "Dish does not belong to the expected restaurant.",
            entity_type="dish",
            entity_id=dish_id,
            details={"field": "restaurant_id"},
        )
    ]


def restaurant_browsing_violations(
    *, restaurant_city, profile_city, restaurant_id: str | None = None
) -> list[Violation]:
    """Browsing still requires the profile city but allows closed restaurants."""
    return city_violations(restaurant_city, profile_city, restaurant_id=restaurant_id)


def restaurant_ordering_violations(
    *,
    is_open,
    restaurant_city,
    profile_city,
    restaurant_id: str | None = None,
) -> list[Violation]:
    return [
        *city_violations(restaurant_city, profile_city, restaurant_id=restaurant_id),
        *restaurant_open_violations(is_open, restaurant_id=restaurant_id),
    ]
