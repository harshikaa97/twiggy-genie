from collections.abc import Iterable

import sqlalchemy as sa

from app.guardrails.schemas import Violation, ViolationCode, blocking
from app.models import Dish, DishAllergen

CANONICAL_ALLERGENS = ("dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut")
CANONICAL_ALLERGEN_SET = frozenset(CANONICAL_ALLERGENS)

ALIASES = {
    "peanuts": "peanut",
    "tree_nuts": "tree_nut",
    "milk": "dairy",
    "eggs": "egg",
    "soya": "soy",
}


def allergen(value):
    """Reuse the project-wide allergen normalization rule."""
    if isinstance(value, str):
        key = "_".join(value.lower().split())
        return ALIASES.get(key, key)
    return value


class InvalidAllergenData(ValueError):
    pass


def normalize_allergen_token(value) -> str:
    if not isinstance(value, str):
        raise InvalidAllergenData("Allergen token must be a string.")
    token = allergen(value)
    if token not in CANONICAL_ALLERGEN_SET:
        raise InvalidAllergenData("Allergen token is not canonical.")
    return token


def normalize_allergen_list(values, *, field: str = "allergens") -> tuple[str, ...]:
    if values is None or not isinstance(values, (list, tuple, set, frozenset)):
        raise InvalidAllergenData(f"{field} must be an explicit list of allergen tokens.")
    return tuple(normalize_allergen_token(value) for value in values)


def resolve_exclusions(profile_allergens, additional_allergens=None) -> frozenset[str]:
    if profile_allergens is None:
        raise InvalidAllergenData("Profile allergens are required.")
    profile_tokens = set(normalize_allergen_list(profile_allergens, field="profile allergens"))
    additional = set()
    if additional_allergens is not None:
        additional = set(
            normalize_allergen_list(additional_allergens, field="additional excluded allergens")
        )
    return frozenset(profile_tokens | additional)


def dish_allergen_violations(
    excluded_allergens: Iterable[str],
    dish_allergens,
    *,
    dish_id: str | None = None,
) -> list[Violation]:
    # Validate the exclusion set too: invalid profile data must fail closed.
    try:
        excluded = set()
        for token in excluded_allergens:
            excluded.add(normalize_allergen_token(token))
    except (InvalidAllergenData, TypeError):
        return [
            blocking(
                ViolationCode.UNKNOWN_ALLERGEN_DATA,
                "Excluded allergen data is missing or invalid; safety checks fail closed.",
                entity_type="profile",
                details={"field": "allergens"},
            )
        ]

    if dish_allergens is None or not isinstance(dish_allergens, (list, tuple, set, frozenset)):
        return [
            blocking(
                ViolationCode.UNKNOWN_ALLERGEN_DATA,
                "Dish allergen data is missing or invalid; safety checks fail closed.",
                entity_type="dish",
                entity_id=dish_id,
                details={"reason": "missing_or_invalid"},
            )
        ]

    violations = []
    normalized = []
    unknown = False
    for token in dish_allergens:
        try:
            normalized.append(normalize_allergen_token(token))
        except InvalidAllergenData:
            unknown = True
    if unknown:
        violations.append(
            blocking(
                ViolationCode.UNKNOWN_ALLERGEN_DATA,
                "Dish contains an unknown allergen token; safety checks fail closed.",
                entity_type="dish",
                entity_id=dish_id,
                details={"reason": "unknown_token"},
            )
        )
    conflicts = sorted(set(normalized) & excluded)
    if conflicts:
        violations.append(
            blocking(
                ViolationCode.ALLERGEN_CONFLICT,
                "Dish contains an allergen excluded by the current profile.",
                entity_type="dish",
                entity_id=dish_id,
                details={"allergens": conflicts},
            )
        )
    return violations


def evaluate_allergens_for_profile(
    profile_allergens,
    additional_excluded_allergens,
    dish_allergens,
    *,
    dish_id: str | None = None,
) -> list[Violation]:
    try:
        excluded = resolve_exclusions(profile_allergens, additional_excluded_allergens)
    except InvalidAllergenData:
        return [
            blocking(
                ViolationCode.UNKNOWN_ALLERGEN_DATA,
                "Profile allergen information is missing or invalid; safety checks fail closed.",
                entity_type="profile",
                details={"field": "allergens"},
            )
        ]
    return dish_allergen_violations(excluded, dish_allergens, dish_id=dish_id)


def sql_allergen_conditions(profile_allergens, additional_allergens=None) -> list:
    try:
        excluded = resolve_exclusions(profile_allergens, additional_allergens)
    except InvalidAllergenData:
        return [sa.false()]
    conditions = [
        ~sa.select(DishAllergen.dish_id)
        .where(
            DishAllergen.dish_id == Dish.id,
            sa.or_(
                DishAllergen.allergen.is_(None),
                DishAllergen.allergen.notin_(list(CANONICAL_ALLERGENS)),
            ),
        )
        .exists()
    ]
    if excluded:
        conditions.append(
            ~sa.select(DishAllergen.dish_id)
            .where(
                DishAllergen.dish_id == Dish.id,
                DishAllergen.allergen.in_(sorted(excluded)),
            )
            .exists()
        )
    return conditions
