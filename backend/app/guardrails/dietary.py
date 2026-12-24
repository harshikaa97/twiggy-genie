from dataclasses import dataclass

import sqlalchemy as sa

from app.guardrails.schemas import Violation, ViolationCode, blocking
from app.models import Diet, Dish, VegType

VALID_VEG_TYPES = frozenset(VegType)


class InvalidDietaryData(ValueError):
    pass


@dataclass(frozen=True)
class DietRule:
    allowed_veg_types: frozenset[VegType]
    require_jain_friendly: bool = False


DIET_RULES = {
    Diet.veg: DietRule(frozenset({VegType.veg})),
    Diet.jain: DietRule(frozenset({VegType.veg}), require_jain_friendly=True),
    Diet.eggetarian: DietRule(frozenset({VegType.veg, VegType.egg})),
    Diet.nonveg: DietRule(frozenset(VegType)),
}


def normalize_diet(value) -> Diet:
    if isinstance(value, Diet):
        return value
    if isinstance(value, str):
        try:
            return Diet(value.strip().lower())
        except ValueError:
            pass
    raise InvalidDietaryData("Invalid or missing dietary preference.")


def diet_rule(diet) -> DietRule:
    return DIET_RULES[normalize_diet(diet)]


def effective_diet_rule(profile_diet, request_diet=None, *, request_jain_only=False) -> DietRule:
    """Intersect profile and request constraints. Request values can only narrow."""
    if profile_diet is None:
        raise InvalidDietaryData("Profile dietary preference is required.")
    if not isinstance(request_jain_only, bool):
        raise InvalidDietaryData("Jain-only request flag must be a boolean.")
    rule = diet_rule(profile_diet)
    if request_diet is not None:
        requested = diet_rule(request_diet)
        rule = DietRule(
            rule.allowed_veg_types & requested.allowed_veg_types,
            rule.require_jain_friendly or requested.require_jain_friendly,
        )
    if request_jain_only:
        jain = DIET_RULES[Diet.jain]
        rule = DietRule(
            rule.allowed_veg_types & jain.allowed_veg_types,
            rule.require_jain_friendly or jain.require_jain_friendly,
        )
    return rule


def normalize_veg_type(value) -> VegType:
    if isinstance(value, VegType):
        return value
    if isinstance(value, str):
        try:
            return VegType(value)
        except ValueError:
            pass
    raise InvalidDietaryData("Invalid or missing dish dietary category.")


def dish_diet_violations(
    rule: DietRule,
    *,
    veg_type,
    jain_friendly,
    dish_id: str | None = None,
) -> list[Violation]:
    try:
        category = normalize_veg_type(veg_type)
    except InvalidDietaryData:
        return [
            blocking(
                ViolationCode.INVALID_DIETARY_DATA,
                "Dish dietary category is missing or invalid; safety checks fail closed.",
                entity_type="dish",
                entity_id=dish_id,
                details={"field": "veg_type"},
            )
        ]
    if type(jain_friendly) is not bool:
        return [
            blocking(
                ViolationCode.INVALID_DIETARY_DATA,
                "Dish Jain label is missing or invalid; safety checks fail closed.",
                entity_type="dish",
                entity_id=dish_id,
                details={"field": "jain_friendly"},
            )
        ]
    violations = []
    if category not in rule.allowed_veg_types:
        violations.append(
            blocking(
                ViolationCode.DIET_VIOLATION,
                f"Dish category '{category.value}' is not allowed by the dietary profile.",
                entity_type="dish",
                entity_id=dish_id,
                details={
                    "veg_type": category.value,
                    "allowed_veg_types": sorted(v.value for v in rule.allowed_veg_types),
                },
            )
        )
    elif rule.require_jain_friendly and not jain_friendly:
        violations.append(
            blocking(
                ViolationCode.DIET_VIOLATION,
                "Jain profile requires a Jain-friendly vegetarian dish.",
                entity_type="dish",
                entity_id=dish_id,
                details={
                    "veg_type": category.value,
                    "jain_friendly": False,
                    "require_jain_friendly": True,
                },
            )
        )
    return violations


def dish_diet_allowed(rule: DietRule, *, veg_type, jain_friendly) -> bool:
    return not dish_diet_violations(rule, veg_type=veg_type, jain_friendly=jain_friendly)


def evaluate_diet_for_profile(
    profile_diet,
    *,
    veg_type,
    jain_friendly,
    dish_id: str | None = None,
    request_diet=None,
    request_jain_only: bool = False,
) -> list[Violation]:
    try:
        rule = effective_diet_rule(profile_diet, request_diet, request_jain_only=request_jain_only)
    except InvalidDietaryData:
        return [
            blocking(
                ViolationCode.INVALID_DIETARY_DATA,
                "Profile dietary information is missing or invalid; safety checks fail closed.",
                entity_type="profile",
                details={"field": "diet"},
            )
        ]
    return dish_diet_violations(
        rule, veg_type=veg_type, jain_friendly=jain_friendly, dish_id=dish_id
    )


def sql_diet_conditions(rule: DietRule) -> list:
    allowed = sorted(v.value for v in rule.allowed_veg_types)
    conditions = [
        Dish.veg_type.in_(sorted(v.value for v in VALID_VEG_TYPES)),
        Dish.veg_type.in_(allowed),
    ]
    if rule.require_jain_friendly:
        conditions.append(Dish.jain_friendly.is_(True))
    return conditions


def sql_profile_diet_conditions(
    profile_diet, request_diet=None, *, request_jain_only: bool = False
) -> list:
    try:
        rule = effective_diet_rule(profile_diet, request_diet, request_jain_only=request_jain_only)
    except InvalidDietaryData:
        return [sa.false()]
    return sql_diet_conditions(rule)
