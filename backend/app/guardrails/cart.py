from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.guardrails import allergens as allergen_policy
from app.guardrails import availability, dietary
from app.guardrails.money import MoneyError, parse_money
from app.guardrails.schemas import (
    GuardrailResult,
    Violation,
    ViolationCode,
    blocking,
    make_result,
)

MIN_QUANTITY = 1
MAX_QUANTITY_PER_ITEM = 50


class InvalidQuantity(ValueError):
    pass


@dataclass(frozen=True)
class CartDish:
    id: str
    restaurant_id: str
    price: Any
    veg_type: Any
    jain_friendly: Any
    allergens: Any = None

    @classmethod
    def from_attributes(cls, dish, allergen_tokens):
        return cls(
            id=dish.id,
            restaurant_id=dish.restaurant_id,
            price=dish.price,
            veg_type=dish.veg_type,
            jain_friendly=dish.jain_friendly,
            allergens=allergen_tokens,
        )


@dataclass(frozen=True)
class CartLine:
    dish: CartDish
    quantity: Any


class CartValidationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    result: GuardrailResult
    subtotal: Decimal | None
    line_count: int

    @property
    def allowed(self) -> bool:
        return self.result.allowed

    @property
    def violations(self) -> list[Violation]:
        return self.result.violations


def validate_quantity(quantity, *, dish_id: str | None = None) -> list[Violation]:
    if type(quantity) is int and MIN_QUANTITY <= quantity <= MAX_QUANTITY_PER_ITEM:
        return []
    return [
        blocking(
            ViolationCode.INVALID_QUANTITY,
            f"Quantity must be an integer between {MIN_QUANTITY} and {MAX_QUANTITY_PER_ITEM}.",
            entity_type="dish",
            entity_id=dish_id,
            details={"min": MIN_QUANTITY, "max": MAX_QUANTITY_PER_ITEM},
        )
    ]


def validate_single_restaurant(
    lines: Sequence[CartLine], *, cart_restaurant_id: str | None = None
) -> list[Violation]:
    violations = []
    restaurant_ids = set()
    for line in lines:
        restaurant_id = line.dish.restaurant_id
        if not isinstance(restaurant_id, str) or not restaurant_id:
            violations.append(
                blocking(
                    ViolationCode.DISH_RESTAURANT_MISMATCH,
                    "Dish is missing its restaurant reference.",
                    entity_type="dish",
                    entity_id=line.dish.id,
                    details={"field": "restaurant_id"},
                )
            )
            continue
        restaurant_ids.add(restaurant_id)
        if cart_restaurant_id is not None and restaurant_id != cart_restaurant_id:
            violations.append(
                blocking(
                    ViolationCode.MIXED_RESTAURANT_CART,
                    "All cart items must belong to the cart's restaurant.",
                    entity_type="dish",
                    entity_id=line.dish.id,
                    details={
                        "restaurant_id": restaurant_id,
                        "cart_restaurant_id": cart_restaurant_id,
                    },
                )
            )
    if len(restaurant_ids) > 1:
        violations.append(
            blocking(
                ViolationCode.MIXED_RESTAURANT_CART,
                "A cart can contain dishes from only one restaurant.",
                entity_type="cart",
                details={"restaurant_ids": sorted(restaurant_ids)},
            )
        )
    return violations


def validate_nonempty_cart(lines: Sequence[CartLine]) -> list[Violation]:
    if lines:
        return []
    return [
        blocking(
            ViolationCode.CART_EMPTY,
            "Cart must contain at least one item for checkout.",
            entity_type="cart",
        )
    ]


def calculate_subtotal(lines: Sequence[CartLine]) -> Decimal:
    """Sum server-side dish prices with Decimal arithmetic. Client totals are ignored."""
    total = Decimal("0")
    for line in lines:
        if validate_quantity(line.quantity, dish_id=line.dish.id):
            raise InvalidQuantity("Cannot calculate a subtotal with an invalid quantity.")
        price = parse_money(line.dish.price)
        total += price * Decimal(line.quantity)
    return total


def validate_cart(
    *,
    profile_diet,
    profile_allergens,
    lines: Sequence[CartLine],
    cart_restaurant_id: str | None = None,
    profile_city=None,
    restaurant_city=None,
    restaurant_is_open=None,
    request_diet=None,
    request_jain_only: bool = False,
    additional_excluded_allergens=None,
    require_nonempty: bool = False,
) -> CartValidationResult:
    """Validate a cart without persisting it or removing unsafe items."""
    violations: list[Violation] = []

    if require_nonempty:
        violations.extend(validate_nonempty_cart(lines))
    if profile_city is not None or restaurant_city is not None:
        violations.extend(
            availability.city_violations(
                restaurant_city, profile_city, restaurant_id=cart_restaurant_id
            )
        )
    if restaurant_is_open is not None:
        violations.extend(
            availability.restaurant_open_violations(
                restaurant_is_open, restaurant_id=cart_restaurant_id
            )
        )
    violations.extend(validate_single_restaurant(lines, cart_restaurant_id=cart_restaurant_id))

    rule = None
    try:
        rule = dietary.effective_diet_rule(
            profile_diet, request_diet, request_jain_only=request_jain_only
        )
    except dietary.InvalidDietaryData:
        violations.append(
            blocking(
                ViolationCode.INVALID_DIETARY_DATA,
                "Profile dietary information is missing or invalid; safety checks fail closed.",
                entity_type="profile",
                details={"field": "diet"},
            )
        )

    exclusions = None
    try:
        exclusions = allergen_policy.resolve_exclusions(
            profile_allergens, additional_excluded_allergens
        )
    except allergen_policy.InvalidAllergenData:
        violations.append(
            blocking(
                ViolationCode.UNKNOWN_ALLERGEN_DATA,
                "Profile allergen information is missing or invalid; safety checks fail closed.",
                entity_type="profile",
                details={"field": "allergens"},
            )
        )

    subtotal = Decimal("0")
    subtotal_valid = True
    for line in lines:
        dish = line.dish
        quantity_violations = validate_quantity(line.quantity, dish_id=dish.id)
        violations.extend(quantity_violations)
        if rule is not None:
            violations.extend(
                dietary.dish_diet_violations(
                    rule,
                    veg_type=dish.veg_type,
                    jain_friendly=dish.jain_friendly,
                    dish_id=dish.id,
                )
            )
        if exclusions is not None:
            violations.extend(
                allergen_policy.dish_allergen_violations(
                    exclusions, dish.allergens, dish_id=dish.id
                )
            )
        if quantity_violations:
            subtotal_valid = False
            continue
        try:
            price = parse_money(dish.price)
        except MoneyError:
            subtotal_valid = False
            violations.append(
                blocking(
                    ViolationCode.INVALID_AMOUNT,
                    "Dish price is missing or invalid; totals fail closed.",
                    entity_type="dish",
                    entity_id=dish.id,
                    details={"field": "price"},
                )
            )
            continue
        subtotal += price * Decimal(line.quantity)

    return CartValidationResult(
        result=make_result(violations),
        subtotal=subtotal if subtotal_valid else None,
        line_count=len(lines),
    )
