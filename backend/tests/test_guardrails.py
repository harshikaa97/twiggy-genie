from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.guardrails import (
    allergens,
    availability,
    budget,
    cart,
    confirmations,
    dietary,
    money,
    ownership,
)
from app.guardrails.schemas import Severity, ViolationCode
from app.models import Dish, DishAllergen, Restaurant
from app.repositories import discovery as discovery_repo
from app.schemas.discovery import MenuFilters

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def dish(
    dish_id="D1",
    *,
    restaurant_id="R1",
    price=Decimal("100.00"),
    veg_type="veg",
    jain_friendly=False,
    allergen_tokens=None,
):
    return cart.CartDish(
        id=dish_id,
        restaurant_id=restaurant_id,
        price=price,
        veg_type=veg_type,
        jain_friendly=jain_friendly,
        allergens=[] if allergen_tokens is None else allergen_tokens,
    )


def line(dish_obj=None, quantity=1):
    return cart.CartLine(dish=dish_obj or dish(), quantity=quantity)


def codes(violations):
    return {violation.code for violation in violations}


# ---------------------------------------------------------------------------
# Dietary policy
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("diet", "veg_type", "jain_friendly", "allowed"),
    [
        ("veg", "veg", False, True),
        ("veg", "veg", True, True),
        ("veg", "egg", False, False),
        ("veg", "nonveg", False, False),
        ("jain", "veg", True, True),
        ("jain", "veg", False, False),
        ("jain", "egg", False, False),
        ("jain", "nonveg", False, False),
        ("eggetarian", "veg", False, True),
        ("eggetarian", "veg", True, True),
        ("eggetarian", "egg", False, True),
        ("eggetarian", "nonveg", False, False),
        ("nonveg", "veg", False, True),
        ("nonveg", "veg", True, True),
        ("nonveg", "egg", False, True),
        ("nonveg", "nonveg", False, True),
    ],
)
def test_diet_compatibility_matrix(diet, veg_type, jain_friendly, allowed):
    violations = dietary.dish_diet_violations(
        dietary.diet_rule(diet),
        veg_type=veg_type,
        jain_friendly=jain_friendly,
        dish_id="D1",
    )
    assert (not violations) is allowed
    if not allowed:
        assert codes(violations) == {ViolationCode.DIET_VIOLATION}
        assert violations[0].entity_id == "D1"


@pytest.mark.parametrize("value", [None, "", "vegetarian", "egg", 1])
def test_invalid_profile_diet_fails_closed(value):
    with pytest.raises(dietary.InvalidDietaryData):
        dietary.effective_diet_rule(value)
    result = dietary.evaluate_diet_for_profile(
        value, veg_type="veg", jain_friendly=False, dish_id="D1"
    )
    assert codes(result) == {ViolationCode.INVALID_DIETARY_DATA}
    assert result[0].entity_type == "profile"


@pytest.mark.parametrize("value", [None, "", "vegan", "VEG", 1])
def test_invalid_dish_category_fails_closed_for_every_diet(value):
    for diet in ("veg", "jain", "eggetarian", "nonveg"):
        result = dietary.dish_diet_violations(
            dietary.diet_rule(diet),
            veg_type=value,
            jain_friendly=False,
            dish_id="D1",
        )
        assert codes(result) == {ViolationCode.INVALID_DIETARY_DATA}


@pytest.mark.parametrize("value", [None, "yes", 1, 0])
def test_invalid_jain_flag_fails_closed(value):
    result = dietary.dish_diet_violations(
        dietary.diet_rule("veg"),
        veg_type="veg",
        jain_friendly=value,
        dish_id="D1",
    )
    assert codes(result) == {ViolationCode.INVALID_DIETARY_DATA}


@pytest.mark.parametrize(
    ("profile_diet", "request_diet", "request_jain_only", "veg_type", "jain", "expected"),
    [
        ("veg", "nonveg", False, "nonveg", False, False),
        ("veg", "nonveg", False, "veg", False, True),
        ("nonveg", "veg", False, "egg", False, False),
        ("nonveg", "veg", False, "veg", False, True),
        ("jain", "nonveg", False, "veg", False, False),
        ("jain", "nonveg", False, "veg", True, True),
        ("nonveg", None, True, "egg", False, False),
        ("nonveg", None, True, "veg", True, True),
        ("eggetarian", "nonveg", False, "egg", False, True),
    ],
)
def test_request_preferences_only_narrow_profile(
    profile_diet, request_diet, request_jain_only, veg_type, jain, expected
):
    rule = dietary.effective_diet_rule(
        profile_diet, request_diet, request_jain_only=request_jain_only
    )
    assert dietary.dish_diet_allowed(rule, veg_type=veg_type, jain_friendly=jain) is expected


# ---------------------------------------------------------------------------
# Allergen policy
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("profile", "additional", "dish_tokens", "expected_codes"),
    [
        (["peanut"], None, ["peanut"], {ViolationCode.ALLERGEN_CONFLICT}),
        (
            ["dairy", "soy"],
            None,
            ["soy", "dairy"],
            {ViolationCode.ALLERGEN_CONFLICT},
        ),
        (["peanut"], None, [], set()),
        (["peanut"], None, ["dairy", "soy"], set()),
        (["peanut"], ["dairy"], ["dairy"], {ViolationCode.ALLERGEN_CONFLICT}),
        (["soy"], ["dairy"], ["peanut"], set()),
        (["soy"], None, None, {ViolationCode.UNKNOWN_ALLERGEN_DATA}),
        ([], None, None, {ViolationCode.UNKNOWN_ALLERGEN_DATA}),
        (None, None, [], {ViolationCode.UNKNOWN_ALLERGEN_DATA}),
        ([], None, "soy", {ViolationCode.UNKNOWN_ALLERGEN_DATA}),
        ([], None, ["soy", None], {ViolationCode.UNKNOWN_ALLERGEN_DATA}),
        ([], None, ["sesame"], {ViolationCode.UNKNOWN_ALLERGEN_DATA}),
        ([], None, ["peanuts", "unknown"], {ViolationCode.UNKNOWN_ALLERGEN_DATA}),
        (["peanut"], ["sesame"], [], {ViolationCode.UNKNOWN_ALLERGEN_DATA}),
    ],
)
def test_allergen_policy(profile, additional, dish_tokens, expected_codes):
    violations = allergens.evaluate_allergens_for_profile(
        profile, additional, dish_tokens, dish_id="D1"
    )
    assert codes(violations) == expected_codes
    if expected_codes:
        assert all(v.severity is Severity.blocking for v in violations)


def test_allergen_and_diet_conflicts_combine():
    result = cart.validate_cart(
        profile_diet="jain",
        profile_allergens=["dairy"],
        lines=[line(dish(veg_type="nonveg", jain_friendly=False, allergen_tokens=["dairy"]))],
    )
    assert not result.allowed
    assert set(result.result.codes()) == {
        ViolationCode.DIET_VIOLATION,
        ViolationCode.ALLERGEN_CONFLICT,
    }


def test_vegetarian_and_jain_labels_do_not_imply_allergen_free():
    result = cart.validate_cart(
        profile_diet="jain",
        profile_allergens=["dairy"],
        lines=[line(dish(veg_type="veg", jain_friendly=True, allergen_tokens=["dairy"]))],
    )
    assert not result.allowed
    assert ViolationCode.ALLERGEN_CONFLICT in result.result.codes()


def test_allergen_normalization_and_exclusions():
    assert allergens.resolve_exclusions(["milk"], ["tree nuts", "soya"]) == frozenset(
        {"dairy", "tree_nut", "soy"}
    )
    violations = allergens.dish_allergen_violations(
        ["peanut", "tree_nut"], [" Peanuts ", "tree_nuts"], dish_id="D1"
    )
    assert codes(violations) == {ViolationCode.ALLERGEN_CONFLICT}
    assert violations[0].details["allergens"] == ["peanut", "tree_nut"]


def test_unknown_and_null_allergen_helpers():
    with pytest.raises(allergens.InvalidAllergenData):
        allergens.resolve_exclusions(None)
    with pytest.raises(allergens.InvalidAllergenData):
        allergens.resolve_exclusions(["sesame"])
    with pytest.raises(allergens.InvalidAllergenData):
        allergens.resolve_exclusions([], ["unknown"])
    with pytest.raises(allergens.InvalidAllergenData):
        allergens.normalize_allergen_token(None)


# ---------------------------------------------------------------------------
# Availability and delivery eligibility
# ---------------------------------------------------------------------------


def test_restaurant_availability_authority():
    assert availability.restaurant_open_violations(True) == []
    assert codes(availability.restaurant_open_violations(False)) == {
        ViolationCode.RESTAURANT_CLOSED
    }
    for invalid in (None, "true", 1):
        assert codes(availability.restaurant_open_violations(invalid)) == {
            ViolationCode.RESTAURANT_CLOSED
        }


def test_browsing_allows_closed_but_ordering_blocks():
    assert (
        availability.restaurant_browsing_violations(
            restaurant_city="Pune", profile_city="Pune", restaurant_id="R1"
        )
        == []
    )
    assert codes(
        availability.restaurant_browsing_violations(
            restaurant_city="Delhi", profile_city="Pune", restaurant_id="R1"
        )
    ) == {ViolationCode.CITY_MISMATCH}
    ordering = availability.restaurant_ordering_violations(
        is_open=False, restaurant_city="Pune", profile_city="Pune", restaurant_id="R1"
    )
    assert codes(ordering) == {ViolationCode.RESTAURANT_CLOSED}
    assert codes(
        availability.restaurant_ordering_violations(
            is_open=True, restaurant_city="Delhi", profile_city="Pune", restaurant_id="R1"
        )
    ) == {ViolationCode.CITY_MISMATCH}


def test_city_and_dish_restaurant_consistency():
    for restaurant_city, profile_city in (
        ("Pune", "Pune"),
        (None, "Pune"),
        ("Pune", None),
        ("pune", "Pune"),
    ):
        violations = availability.city_violations(restaurant_city, profile_city)
        assert (not violations) is (restaurant_city == profile_city == "Pune")
    assert availability.dish_restaurant_violations("R1", "R1", dish_id="D1") == []
    assert codes(availability.dish_restaurant_violations("R2", "R1", dish_id="D1")) == {
        ViolationCode.DISH_RESTAURANT_MISMATCH
    }
    assert codes(availability.dish_restaurant_violations(None, "R1")) == {
        ViolationCode.DISH_RESTAURANT_MISMATCH
    }


# ---------------------------------------------------------------------------
# Cart primitives
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("quantity", [1, 2, 50])
def test_valid_quantities(quantity):
    assert cart.validate_quantity(quantity, dish_id="D1") == []


@pytest.mark.parametrize(
    "quantity",
    [0, -1, 51, 100, 1.5, 1.0, True, False, None, "2", Decimal("1")],
)
def test_invalid_quantities(quantity):
    violations = cart.validate_quantity(quantity, dish_id="D1")
    assert codes(violations) == {ViolationCode.INVALID_QUANTITY}
    assert violations[0].entity_id == "D1"


def test_cart_empty_requires_nonempty_only_for_checkout():
    empty = cart.validate_cart(profile_diet="veg", profile_allergens=[], lines=[])
    assert empty.allowed and empty.subtotal == Decimal("0")
    checkout = cart.validate_cart(
        profile_diet="veg", profile_allergens=[], lines=[], require_nonempty=True
    )
    assert not checkout.allowed
    assert checkout.result.codes() == [ViolationCode.CART_EMPTY]


def test_mixed_restaurant_cart():
    result = cart.validate_cart(
        profile_diet="nonveg",
        profile_allergens=[],
        lines=[
            line(dish("D1", restaurant_id="R1")),
            line(dish("D2", restaurant_id="R2")),
        ],
    )
    assert not result.allowed
    assert ViolationCode.MIXED_RESTAURANT_CART in result.result.codes()
    bound = cart.validate_cart(
        profile_diet="nonveg",
        profile_allergens=[],
        lines=[line(dish("D1", restaurant_id="R2"))],
        cart_restaurant_id="R1",
    )
    assert not bound.allowed
    assert ViolationCode.MIXED_RESTAURANT_CART in bound.result.codes()


def test_multiple_unsafe_items_reported_not_removed():
    result = cart.validate_cart(
        profile_diet="veg",
        profile_allergens=["peanut"],
        lines=[
            line(dish("D1", veg_type="egg", allergen_tokens=["peanut"]), quantity=2),
            line(dish("D2", veg_type="veg", allergen_tokens=["peanut"]), quantity=1),
            line(dish("D3", veg_type="veg", allergen_tokens=[]), quantity=1),
        ],
    )
    assert not result.allowed
    assert result.line_count == 3
    entity_ids = {v.entity_id for v in result.violations}
    assert {"D1", "D2"} <= entity_ids
    dish1_codes = {v.code for v in result.violations if v.entity_id == "D1"}
    assert dish1_codes == {ViolationCode.DIET_VIOLATION, ViolationCode.ALLERGEN_CONFLICT}


def test_cart_subtotal_decimal_accuracy():
    lines = [
        line(dish("D1", price=Decimal("99.99")), quantity=2),
        line(dish("D2", price=Decimal("0.01")), quantity=3),
    ]
    assert cart.calculate_subtotal(lines) == Decimal("200.01")
    result = cart.validate_cart(profile_diet="nonveg", profile_allergens=[], lines=lines)
    assert result.allowed and result.subtotal == Decimal("200.01")
    assert isinstance(result.subtotal, Decimal)
    assert cart.CartDish.from_attributes(
        SimpleNamespace(
            id="D1",
            restaurant_id="R1",
            price=Decimal("10.00"),
            veg_type="veg",
            jain_friendly=False,
        ),
        [],
    ) == dish("D1", price=Decimal("10.00"))


@pytest.mark.parametrize(
    "price",
    [None, -1, Decimal("-0.01"), Decimal("NaN"), Decimal("Infinity"), float("inf"), True, "abc"],
)
def test_invalid_dish_price_fails_closed(price):
    result = cart.validate_cart(
        profile_diet="nonveg",
        profile_allergens=[],
        lines=[line(dish("D1", price=price))],
    )
    assert not result.allowed
    assert ViolationCode.INVALID_AMOUNT in result.result.codes()
    assert result.subtotal is None
    with pytest.raises(money.MoneyError):
        cart.calculate_subtotal([line(dish("D1", price=price))])


def test_cart_checks_availability_city_and_profile_data():
    result = cart.validate_cart(
        profile_diet=None,
        profile_allergens=None,
        lines=[line(dish("D1", restaurant_id="R2", allergen_tokens=None))],
        cart_restaurant_id="R1",
        profile_city="Pune",
        restaurant_city="Delhi",
        restaurant_is_open=False,
    )
    found = set(result.result.codes())
    assert {
        ViolationCode.INVALID_DIETARY_DATA,
        ViolationCode.UNKNOWN_ALLERGEN_DATA,
        ViolationCode.CITY_MISMATCH,
        ViolationCode.RESTAURANT_CLOSED,
        ViolationCode.MIXED_RESTAURANT_CART,
    } <= found
    assert result.subtotal == Decimal("100.00")


# ---------------------------------------------------------------------------
# Budget policy
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    (
        "total",
        "soft",
        "hard",
        "allowed",
        "exceeded",
        "amount_over",
        "budget_type",
        "severity",
    ),
    [
        (
            Decimal("400.00"),
            Decimal("500"),
            None,
            True,
            False,
            Decimal("0"),
            "profile_default",
            None,
        ),
        (
            Decimal("500.00"),
            Decimal("500"),
            None,
            True,
            False,
            Decimal("0"),
            "profile_default",
            None,
        ),
        (
            Decimal("500.01"),
            Decimal("500"),
            None,
            True,
            True,
            Decimal("0.01"),
            "profile_default",
            Severity.warning,
        ),
        (Decimal("500.00"), None, Decimal("500"), True, False, Decimal("0"), "hard", None),
        (
            Decimal("500.01"),
            None,
            Decimal("500"),
            False,
            True,
            Decimal("0.01"),
            "hard",
            Severity.blocking,
        ),
        (
            Decimal("600.00"),
            Decimal("500"),
            Decimal("700"),
            True,
            False,
            Decimal("0"),
            "hard",
            Severity.warning,
        ),
    ],
)
def test_budget_semantics(total, soft, hard, allowed, exceeded, amount_over, budget_type, severity):
    evaluation = budget.evaluate_budget(total, profile_default_budget=soft, hard_budget=hard)
    assert evaluation.result.allowed is allowed
    assert evaluation.exceeded is exceeded
    assert evaluation.amount_over == amount_over
    assert budget_type in {t.value for t in budget.BudgetType}
    assert evaluation.budget_type.value == budget_type
    budget_violations = [
        v for v in evaluation.result.violations if v.code is ViolationCode.BUDGET_EXCEEDED
    ]
    if severity is None:
        assert budget_violations == []
    else:
        assert budget_violations
        assert all(v.severity is severity for v in budget_violations)


@pytest.mark.parametrize(
    "value",
    [-1, Decimal("-1"), Decimal("NaN"), Decimal("Infinity"), float("nan"), True, "abc"],
)
@pytest.mark.parametrize("field", ["total", "profile_default_budget", "hard_budget"])
def test_invalid_monetary_values(value, field):
    kwargs = {"total": Decimal("100.00"), field: value}
    if field == "total":
        kwargs = {"total": value, "profile_default_budget": Decimal("500")}
    evaluation = budget.evaluate_budget(**kwargs)
    assert not evaluation.result.allowed
    assert ViolationCode.INVALID_AMOUNT in evaluation.result.codes()


def test_missing_total_is_invalid_and_optional_budgets_are_omitted():
    missing = budget.evaluate_budget(None, profile_default_budget=Decimal("500"))
    assert not missing.result.allowed
    assert ViolationCode.INVALID_AMOUNT in missing.result.codes()
    omitted = budget.evaluate_budget(
        Decimal("100.00"), profile_default_budget=None, hard_budget=None
    )
    assert omitted.result.allowed
    assert omitted.applicable_budget is None and omitted.budget_type is None


# ---------------------------------------------------------------------------
# Confirmation primitives
# ---------------------------------------------------------------------------


def confirmation(
    *,
    user_id=None,
    cart_id=None,
    version=1,
    total=Decimal("500.00"),
    snapshot="hash",
    stage="ordinary",
    expires_at=None,
    consumed_at=None,
):
    return SimpleNamespace(
        user_id=user_id if user_id is not None else USER,
        cart_id=cart_id if cart_id is not None else CART,
        cart_version=version,
        cart_total=total,
        cart_snapshot_hash=snapshot,
        confirmation_stage=stage,
        expires_at=expires_at if expires_at is not None else NOW + timedelta(minutes=5),
        consumed_at=consumed_at,
    )


USER = uuid4()
CART = uuid4()


def check_confirm(conf, **overrides):
    params = dict(
        confirmation=conf,
        user_id=USER,
        cart_id=CART,
        cart_user_id=USER,
        cart_version=1,
        cart_total=Decimal("500.00"),
        cart_snapshot_hash="hash",
        now=NOW,
    )
    params.update(overrides)
    return confirmations.validate_confirmation(**params)


def test_confirmation_missing_and_ownership():
    missing = check_confirm(None)
    assert not missing.allowed and missing.codes() == [ViolationCode.CONFIRMATION_REQUIRED]
    wrong_user = check_confirm(confirmation(user_id=uuid4()))
    assert not wrong_user.allowed
    assert wrong_user.codes() == [ViolationCode.CONFIRMATION_NOT_FOUND]
    wrong_cart = check_confirm(confirmation(cart_id=uuid4()))
    assert not wrong_cart.allowed
    assert wrong_cart.codes() == [ViolationCode.CONFIRMATION_NOT_FOUND]
    wrong_cart_owner = check_confirm(confirmation(), cart_user_id=uuid4())
    assert not wrong_cart_owner.allowed
    assert wrong_cart_owner.codes() == [ViolationCode.CART_NOT_FOUND]
    assert str(uuid4()) not in wrong_user.violations[0].message


def test_confirmation_expiry_and_consumption():
    assert check_confirm(confirmation(expires_at=NOW - timedelta(seconds=1))).codes() == [
        ViolationCode.CONFIRMATION_EXPIRED
    ]
    assert check_confirm(confirmation(expires_at=NOW)).codes() == [
        ViolationCode.CONFIRMATION_EXPIRED
    ]
    naive = datetime(2026, 1, 1, 12, 5)
    assert check_confirm(confirmation(expires_at=naive)).codes() == [
        ViolationCode.CONFIRMATION_EXPIRED
    ]
    other_zone = NOW.astimezone(timezone(timedelta(hours=5)))
    assert check_confirm(confirmation(expires_at=other_zone + timedelta(minutes=1))).allowed
    assert check_confirm(confirmation(consumed_at=NOW)).codes() == [
        ViolationCode.CONFIRMATION_ALREADY_USED
    ]
    with pytest.raises(ValueError):
        confirmations.validate_confirmation(
            confirmation=confirmation(),
            user_id=USER,
            cart_id=CART,
            cart_user_id=USER,
            cart_version=1,
            cart_total=Decimal("500.00"),
            cart_snapshot_hash="hash",
            now=datetime(2026, 1, 1, 12, 0),
        )


def test_confirmation_stale_snapshot_and_total():
    assert check_confirm(confirmation(version=2)).codes() == [ViolationCode.CONFIRMATION_STALE]
    assert check_confirm(confirmation(), cart_version=2).codes() == [
        ViolationCode.CONFIRMATION_STALE
    ]
    assert check_confirm(confirmation(snapshot="old")).codes() == [
        ViolationCode.CONFIRMATION_SNAPSHOT_MISMATCH
    ]
    assert check_confirm(confirmation(total=Decimal("499.99"))).codes() == [
        ViolationCode.CONFIRMATION_TOTAL_MISMATCH
    ]
    assert check_confirm(confirmation(stage="bogus")).codes() == [ViolationCode.CONFIRMATION_STALE]


@pytest.mark.parametrize(
    ("total", "stage", "allowed", "expected_code"),
    [
        (Decimal("1999.99"), "ordinary", True, None),
        (Decimal("2000.00"), "ordinary", True, None),
        (Decimal("2000.01"), "ordinary", False, ViolationCode.ADDITIONAL_CONFIRMATION_REQUIRED),
        (Decimal("2000.01"), "high_value", True, None),
        (Decimal("2000.00"), "high_value", True, None),
    ],
)
def test_confirmation_high_value_threshold(total, stage, allowed, expected_code):
    conf = confirmation(total=total, stage=stage)
    result = check_confirm(conf, cart_total=total)
    assert result.allowed is allowed
    if expected_code is not None:
        assert expected_code in result.codes()
    assert confirmations.required_confirmation_stage(total) == (
        "high_value" if total > Decimal("2000") else "ordinary"
    )


def test_confirmation_ttl_uses_settings():
    default = Settings(_env_file=None)
    assert confirmations.confirmation_expiry(NOW, default) == NOW + timedelta(
        seconds=default.confirmation_ttl_seconds
    )
    custom = Settings(_env_file=None, confirmation_ttl_seconds=60)
    assert confirmations.confirmation_expiry(NOW, custom) == NOW + timedelta(minutes=1)
    for ttl in (0, -1, True, "300"):
        with pytest.raises(ValueError):
            confirmations.expiry_from_ttl(NOW, ttl)
    with pytest.raises(ValueError):
        confirmations.expiry_from_ttl(datetime(2026, 1, 1, 12, 0), 300)


# ---------------------------------------------------------------------------
# Ownership primitives
# ---------------------------------------------------------------------------


def test_ownership_checks_are_non_enumerating():
    owner = uuid4()
    other = uuid4()
    assert ownership.ownership_violations(owner, owner) == []
    violations = ownership.ownership_violations(other, owner, code=ViolationCode.CART_NOT_FOUND)
    assert codes(violations) == {ViolationCode.CART_NOT_FOUND}
    assert str(other) not in violations[0].message
    assert ownership.cart_ownership_violations(None, owner)
    assert ownership.confirmation_ownership_violations(other, owner)[0].code is (
        ViolationCode.CONFIRMATION_NOT_FOUND
    )


# ---------------------------------------------------------------------------
# Discovery SQL and in-memory parity
# ---------------------------------------------------------------------------


@pytest.fixture
def catalogue_db():
    engine = sa.create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    for model in (Restaurant, Dish, DishAllergen):
        model.__table__.create(engine)
    rows = [
        dict(
            id="D1",
            restaurant_id="R1",
            veg_type="veg",
            jain_friendly=True,
            allergens=[],
        ),
        dict(
            id="D2",
            restaurant_id="R1",
            veg_type="veg",
            jain_friendly=False,
            allergens=["soy"],
        ),
        dict(
            id="D3",
            restaurant_id="R1",
            veg_type="veg",
            jain_friendly=True,
            allergens=["dairy", "soy"],
        ),
        dict(
            id="D4",
            restaurant_id="R1",
            veg_type="egg",
            jain_friendly=False,
            allergens=[],
        ),
        dict(
            id="D5",
            restaurant_id="R1",
            veg_type="nonveg",
            jain_friendly=False,
            allergens=["peanut"],
        ),
        dict(
            id="D6",
            restaurant_id="R1",
            veg_type="veg",
            jain_friendly=False,
            allergens=[],
        ),
    ]
    with Session(engine) as db:
        for row in rows:
            db.add(
                Dish(
                    id=row["id"],
                    restaurant_id=row["restaurant_id"],
                    name=row["id"],
                    veg_type=row["veg_type"],
                    jain_friendly=row["jain_friendly"],
                    spice_level=0,
                    price=Decimal("100.00"),
                    prep_minutes=10,
                    rating=4.5,
                )
            )
            for token in row["allergens"]:
                db.add(DishAllergen(dish_id=row["id"], allergen=token))
        db.commit()
    try:
        yield engine, rows
    finally:
        engine.dispose()


def test_sql_and_memory_policies_agree(catalogue_db):
    engine, rows = catalogue_db
    with Session(engine) as db:
        for profile_diet in ("veg", "jain", "eggetarian", "nonveg"):
            for profile_allergens in ([], ["soy"]):
                for request_diet in (None, "veg", "jain", "eggetarian", "nonveg"):
                    for jain_only in (False, True):
                        for additional in ([], ["dairy"]):
                            filters = MenuFilters(
                                diet=request_diet,
                                jain_friendly=jain_only,
                                excluded_allergens=additional,
                            )
                            conditions = discovery_repo.dish_conditions(
                                SimpleNamespace(diet=profile_diet, allergens=profile_allergens),
                                filters,
                            )
                            actual = set(
                                db.scalars(
                                    sa.select(Dish.id).where(*conditions).order_by(Dish.id)
                                ).all()
                            )
                            rule = dietary.effective_diet_rule(
                                profile_diet, request_diet, request_jain_only=jain_only
                            )
                            excluded = allergens.resolve_exclusions(profile_allergens, additional)
                            expected = {
                                row["id"]
                                for row in rows
                                if not dietary.dish_diet_violations(
                                    rule,
                                    veg_type=row["veg_type"],
                                    jain_friendly=row["jain_friendly"],
                                    dish_id=row["id"],
                                )
                                and not allergens.dish_allergen_violations(
                                    excluded, row["allergens"], dish_id=row["id"]
                                )
                            }
                            assert actual == expected


def test_sql_fails_closed_on_invalid_profile_data(catalogue_db):
    engine, _ = catalogue_db
    with Session(engine) as db:
        for profile in (
            SimpleNamespace(diet="vegetarian", allergens=[]),
            SimpleNamespace(diet="veg", allergens=None),
            SimpleNamespace(diet="veg", allergens=["sesame"]),
        ):
            conditions = discovery_repo.dish_conditions(profile, MenuFilters())
            assert db.scalars(sa.select(Dish.id).where(*conditions)).all() == []
