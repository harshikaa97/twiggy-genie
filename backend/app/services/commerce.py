import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select as sa_select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.guardrails.budget import evaluate_budget
from app.guardrails.cart import (
    CartDish,
    CartLine,
    validate_quantity,
)
from app.guardrails.cart import validate_cart as validate_cart_primitive
from app.guardrails.confirmations import (
    HIGH_VALUE_THRESHOLD,
    required_confirmation_stage,
)
from app.guardrails.schemas import GuardrailResult
from app.models import (
    Cart,
    Dish,
    DishAllergen,
    Profile,
    Restaurant,
    User,
)
from app.repositories.cart import (
    active_cart,
    add_item,
    bump_version,
    cart_items,
    clear_items,
    get_or_create_active_cart,
    item_by_id,
    load_dish,
    load_restaurant,
    mark_ordered,
    remove_item,
    set_restaurant,
    update_item_quantity,
)
from app.repositories.orders import (
    count_orders,
    create_confirmation,
    create_order,
    create_preview,
    find_existing_confirmation,
    get_confirmation,
    get_order,
    get_preview,
    list_orders,
    order_items,
)
from app.schemas.commerce import (
    CartItemOut,
    CartResponse,
    CartSnapshotItem,
    ConfirmResponse,
    OrderItemOut,
    OrderPreviewResponse,
    OrderResponse,
)
from app.services import order_simulator


def _violation_to_code(violation) -> str:
    return violation.code.value if hasattr(violation, "code") else str(violation.code)


def _guardrail_http(result: GuardrailResult) -> None:
    """Raise appropriate HTTP exception if guardrail blocked."""
    if result.allowed:
        return
    codes = [v.code.value for v in result.blocking]
    code = codes[0] if codes else "guardrail_blocked"
    # 409 for cart state conflicts, 422 for others
    conflict_codes = {
        "CART_EMPTY",
        "MIXED_RESTAURANT_CART",
        "RESTAURANT_CLOSED",
        "CITY_MISMATCH",
        "CONFIRMATION_REQUIRED",
        "CONFIRMATION_EXPIRED",
        "CONFIRMATION_ALREADY_USED",
        "CONFIRMATION_STALE",
        "CONFIRMATION_SNAPSHOT_MISMATCH",
        "CONFIRMATION_TOTAL_MISMATCH",
        "ADDITIONAL_CONFIRMATION_REQUIRED",
        "CART_NOT_FOUND",
        "CONFIRMATION_NOT_FOUND",
    }
    status_code = 409 if code in conflict_codes else 422
    raise HTTPException(
        status_code=status_code,
        detail={
            "error": {
                "code": code,
                "violations": [
                    {
                        "code": v.code.value,
                        "severity": v.severity.value,
                        "message": v.message,
                        "entity_type": v.entity_type,
                        "entity_id": v.entity_id,
                        "details": v.details,
                    }
                    for v in result.violations
                ],
            }
        },
    )


def _get_profile(session: Session, user_id: UUID) -> Profile | None:
    from app.models import Profile

    return session.get(Profile, user_id)


def _cart_subtotal(session: Session, cart_id: UUID) -> Decimal:
    total = Decimal("0")
    for item in cart_items(session, cart_id):
        dish = session.get(Dish, item.dish_id)
        if dish is not None:
            try:
                total += Decimal(str(dish.price)) * Decimal(item.quantity)
            except Exception:
                pass
    return total


def _build_cart_response(session: Session, cart: Cart | None) -> CartResponse:
    if cart is None:
        return CartResponse(
            cart_id=None,
            restaurant_id=None,
            version=1,
            items=[],
            subtotal=Decimal("0"),
            total=Decimal("0"),
        )
    items_out = []
    subtotal = Decimal("0")
    for item in cart_items(session, cart.id):
        dish = session.get(Dish, item.dish_id)
        if dish is None:
            continue
        unit_price = Decimal(str(dish.price))
        line_total = unit_price * Decimal(item.quantity)
        subtotal += line_total
        items_out.append(
            CartItemOut(
                item_id=item.id,
                dish_id=dish.id,
                name=dish.name,
                quantity=item.quantity,
                unit_price=unit_price,
                line_total=line_total,
            )
        )
    warnings = []
    if cart.hard_budget is not None and subtotal > cart.hard_budget:
        warnings.append(
            f"Cart total ({subtotal:.2f}) exceeds the hard budget ({cart.hard_budget:.2f}). "
            "Reduce or remove items before checkout."
        )
    return CartResponse(
        cart_id=cart.id,
        restaurant_id=cart.restaurant_id,
        version=cart.version,
        items=items_out,
        subtotal=subtotal,
        total=subtotal,
        hard_budget=cart.hard_budget,
        warnings=warnings,
    )


def _reject_budget_increase(cart: Cart, previous_total: Decimal, proposed_total: Decimal) -> None:
    if cart.hard_budget is not None and proposed_total > cart.hard_budget and proposed_total > previous_total:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "error": {
                    "code": "BUDGET_EXCEEDED",
                    "message": "This change would exceed the active hard budget. Reduce the quantity or remove an item first.",
                }
            },
        )


def _validate_cart(
    session: Session,
    cart: Cart,
    profile: Profile | None,
    restaurant: Restaurant | None,
    *,
    require_nonempty: bool = False,
) -> GuardrailResult:

    lines = []
    for item in cart_items(session, cart.id):
        dish = session.get(Dish, item.dish_id)
        if dish is None:
            continue
        # Load allergens for this dish
        dish_allergens = [
            r.allergen
            for r in session.scalars(
                sa_select(DishAllergen).where(DishAllergen.dish_id == dish.id)
            ).all()
        ]
        cd = CartDish.from_attributes(dish, dish_allergens)
        lines.append(CartLine(dish=cd, quantity=item.quantity))

    if restaurant is None:
        profile_city = None
    else:
        profile_city = getattr(profile, "city", None) if profile else None

    return validate_cart_primitive(
        profile_diet=getattr(profile, "diet", None) if profile else None,
        profile_allergens=getattr(profile, "allergens", None) if profile else None,
        lines=lines,
        cart_restaurant_id=cart.restaurant_id,
        profile_city=profile_city,
        restaurant_city=getattr(restaurant, "city", None) if restaurant else None,
        restaurant_is_open=restaurant.is_open if restaurant else None,
        request_diet=None,
        request_jain_only=False,
        additional_excluded_allergens=None,
        require_nonempty=require_nonempty,
    ).result


def _snapshot_hash(session: Session, cart: Cart) -> str:
    data = ""
    for item in cart_items(session, cart.id):
        dish = session.get(Dish, item.dish_id)
        if dish is not None:
            data += f"{dish.id}:{item.quantity};"
    data += f"v{cart.version};"
    data += f"r{cart.restaurant_id};"
    data += f"hb{cart.hard_budget};"
    return hashlib.sha256(data.encode()).hexdigest()


def _estimated_delivery(session: Session, profile: Profile, restaurant: Restaurant) -> int | None:
    if profile is None or restaurant is None or not restaurant.is_open:
        return None
    if profile.latitude is None or profile.longitude is None:
        return None
    from app.core.config import get_settings
    from app.services.delivery import journey

    settings = get_settings()
    try:
        trip = journey(
            (profile.latitude, profile.longitude),
            (restaurant.lat, restaurant.lng),
            settings.delivery_road_factor,
            settings.delivery_speed_kmph,
        )
    except Exception:
        return None
    return trip.travel_minutes


def _max_prep(session: Session, cart_id) -> int:
    maxp = 0
    for item in cart_items(session, cart_id):
        dish = session.get(Dish, item.dish_id)
        if dish is not None and dish.prep_minutes > maxp:
            maxp = dish.prep_minutes
    return maxp


# ============================================================
# Cart endpoints
# ============================================================


def get_cart(session: Session, user_id: UUID) -> CartResponse:
    cart = get_or_create_active_cart(session, user_id)
    return _build_cart_response(session, cart)


def add_cart_item(session: Session, user_id: UUID, dish_id: str, quantity: int) -> CartResponse:
    # Validate quantity
    qv = validate_quantity(quantity, dish_id=dish_id)
    if qv:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"error": {"code": qv[0].code.value, "message": qv[0].message}},
        )

    dish = load_dish(session, dish_id)
    if dish is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail={"error": {"code": "dish_not_found"}}
        )

    restaurant = load_restaurant(session, dish.restaurant_id)
    if restaurant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": {"code": "restaurant_not_found"}},
        )

    cart = get_or_create_active_cart(session, user_id)
    previous_total = _cart_subtotal(session, cart.id)

    # If cart has a different restaurant, that's a conflict on add? We allow setting if empty.
    if cart.restaurant_id is not None and cart.restaurant_id != restaurant.id:
        # Mixed restaurant conflict
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": {
                    "code": "MIXED_RESTAURANT_CART",
                    "message": "Cart already contains items from another restaurant.",
                }
            },
        )

    if cart.restaurant_id is None:
        set_restaurant(session, cart, restaurant.id)

    add_item(session, cart, dish_id, quantity)
    bump_version(cart)
    _reject_budget_increase(cart, previous_total, _cart_subtotal(session, cart.id))

    profile = _get_profile(session, user_id)

    # Guardrail validation
    result = _validate_cart(session, cart, profile, restaurant, require_nonempty=True)
    _guardrail_http(result)

    session.commit()
    return _build_cart_response(session, cart)


def update_cart_item(session: Session, user_id: UUID, item_id: UUID, quantity: int) -> CartResponse:
    qv = validate_quantity(quantity, dish_id=None)
    if qv:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"error": {"code": qv[0].code.value, "message": qv[0].message}},
        )

    cart = active_cart(session, user_id, lock=True)
    if cart is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail={"error": {"code": "CART_NOT_FOUND"}}
        )

    item = item_by_id(session, item_id)
    if item is None or item.cart_id != cart.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail={"error": {"code": "cart_item_not_found"}}
        )

    previous_total = _cart_subtotal(session, cart.id)
    update_item_quantity(session, item_id, quantity)
    bump_version(cart)
    _reject_budget_increase(cart, previous_total, _cart_subtotal(session, cart.id))

    restaurant = load_restaurant(session, cart.restaurant_id) if cart.restaurant_id else None
    profile = _get_profile(session, user_id)

    result = _validate_cart(session, cart, profile, restaurant, require_nonempty=True)
    _guardrail_http(result)

    session.commit()
    return _build_cart_response(session, cart)


def delete_cart_item(session: Session, user_id: UUID, item_id: UUID) -> CartResponse:
    cart = active_cart(session, user_id)
    if cart is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail={"error": {"code": "CART_NOT_FOUND"}}
        )

    item = item_by_id(session, item_id)
    if item is None or item.cart_id != cart.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail={"error": {"code": "cart_item_not_found"}}
        )

    remove_item(session, item_id)
    bump_version(cart)

    # If cart is now empty, clear restaurant
    if not cart_items(session, cart.id):
        set_restaurant(session, cart, None)

    profile = _get_profile(session, user_id)
    restaurant = load_restaurant(session, cart.restaurant_id) if cart.restaurant_id else None
    result = _validate_cart(session, cart, profile, restaurant, require_nonempty=False)
    _guardrail_http(result)

    session.commit()
    return _build_cart_response(session, cart)


def clear_cart(session: Session, user_id: UUID) -> CartResponse:
    cart = active_cart(session, user_id)
    if cart is None:
        cart = get_or_create_active_cart(session, user_id)
    clear_items(session, cart.id)
    set_restaurant(session, cart, None)
    bump_version(cart)
    session.commit()
    return _build_cart_response(session, cart)


def set_hard_budget(session: Session, user_id: UUID, hard_budget) -> CartResponse:
    cart = get_or_create_active_cart(session, user_id)
    cart.hard_budget = hard_budget
    bump_version(cart)
    session.commit()
    return _build_cart_response(session, cart)


# ============================================================
# Preview
# ============================================================


def create_preview_service(session: Session, user_id: UUID) -> OrderPreviewResponse:
    cart = active_cart(session, user_id)
    if cart is None or not cart_items(session, cart.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": {"code": "CART_EMPTY", "message": "Cart is empty."}},
        )

    profile = _get_profile(session, user_id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail={"error": {"code": "profile_not_found"}}
        )

    restaurant = load_restaurant(session, cart.restaurant_id) if cart.restaurant_id else None
    if restaurant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": {"code": "restaurant_not_found"}},
        )

    # Guardrail validation (ordering constraints)
    result = _validate_cart(session, cart, profile, restaurant, require_nonempty=True)
    _guardrail_http(result)

    # Compute subtotal
    subtotal = _cart_subtotal(session, cart.id)
    hard_budget = cart.hard_budget

    # Budget check (hard budget blocking)
    budget_eval = evaluate_budget(
        subtotal, profile_default_budget=profile.default_budget, hard_budget=hard_budget
    )
    if not budget_eval.result.allowed:
        _guardrail_http(budget_eval.result)

    # Delivery estimate
    from app.core.config import get_settings
    from app.services.delivery import journey

    settings = get_settings()
    estimated_delivery = None
    if profile.latitude is not None and profile.longitude is not None and restaurant.is_open:
        try:
            trip = journey(
                (profile.latitude, profile.longitude),
                (restaurant.lat, restaurant.lng),
                settings.delivery_road_factor,
                settings.delivery_speed_kmph,
            )
            max_prep = _max_prep(session, cart.id)
            estimated_delivery = trip.travel_minutes + max_prep
        except Exception:
            estimated_delivery = None

    # Required confirmation stages
    required_stages = ["ordinary"]
    if subtotal > HIGH_VALUE_THRESHOLD:
        required_stages = ["ordinary", "high_value"]

    # Snapshot hash
    snap_hash = _snapshot_hash(session, cart)

    # Expires in confirmation_ttl_seconds
    expires_at = datetime.now(UTC) + timedelta(seconds=settings.confirmation_ttl_seconds)

    preview = create_preview(
        session,
        user_id=user_id,
        cart_id=cart.id,
        cart_version=cart.version,
        cart_snapshot_hash=snap_hash,
        subtotal=subtotal,
        total=subtotal,
        estimated_delivery_minutes=estimated_delivery or 0,
        required_confirmation_stages=json.dumps(required_stages),
        expires_at=expires_at,
    )

    # Build items snapshot
    items_snapshot = []
    for item in cart_items(session, cart.id):
        dish = session.get(Dish, item.dish_id)
        if dish is None:
            continue
        unit_price = Decimal(str(dish.price))
        items_snapshot.append(
            CartSnapshotItem(
                dish_id=dish.id,
                name=dish.name,
                quantity=item.quantity,
                unit_price=unit_price,
                line_total=unit_price * Decimal(item.quantity),
            )
        )

    warnings = []
    if budget_eval.result.warnings:
        for w in budget_eval.result.warnings:
            warnings.append(w.message)

    session.commit()

    return OrderPreviewResponse(
        preview_id=preview.id,
        cart_id=cart.id,
        cart_version=cart.version,
        items=items_snapshot,
        subtotal=subtotal,
        total=subtotal,
        currency="INR",
        estimated_delivery_minutes=estimated_delivery,
        required_confirmation_stages=required_stages,
        expires_at=expires_at,
        warnings=warnings,
    )


# ============================================================
# Confirmation
# ============================================================


def confirm_order(
    session: Session, user_id: UUID, preview_id: UUID, stage: str, confirmed: bool
) -> ConfirmResponse:
    if not confirmed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": {
                    "code": "confirmation_not_confirmed",
                    "message": "confirmed must be true.",
                }
            },
        )

    if stage not in ("ordinary", "high_value"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "error": {
                    "code": "invalid_stage",
                    "message": "stage must be ordinary or high_value.",
                }
            },
        )

    preview = get_preview(session, preview_id, user_id)
    if preview is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail={"error": {"code": "preview_not_found"}}
        )

    preview_expires = preview.expires_at
    if preview_expires.tzinfo is None:
        preview_expires = preview_expires.replace(tzinfo=UTC)
    # Check preview not expired
    if preview_expires < datetime.now(UTC) or preview.consumed_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": {"code": "CONFIRMATION_EXPIRED", "message": "Preview expired."}},
        )

    cart = active_cart(session, user_id)
    if cart is None or cart.id != preview.cart_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": {"code": "CART_NOT_FOUND", "message": "Cart not found."}},
        )

    # Check cart version matches
    if cart.version != preview.cart_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": {"code": "CONFIRMATION_STALE", "message": "Cart version changed."}},
        )

    # Check snapshot hash matches current cart
    current_hash = _snapshot_hash(session, cart)
    if current_hash != preview.cart_snapshot_hash:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": {
                    "code": "CONFIRMATION_SNAPSHOT_MISMATCH",
                    "message": "Cart snapshot changed.",
                }
            },
        )

    # Validate stage ordering
    required_stages = json.loads(preview.required_confirmation_stages)
    if stage not in required_stages:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": {"code": "invalid_stage", "message": f"Stage {stage} not required."}},
        )
    # high_value requires prior ordinary confirmation
    if stage == "high_value" and "ordinary" in required_stages:
        # check there's an existing ordinary confirmation for this preview
        existing_ordinary = find_existing_confirmation(
            session,
            user_id=user_id,
            cart_id=cart.id,
            cart_version=cart.version,
            cart_snapshot_hash=preview.cart_snapshot_hash,
            cart_total=preview.total,
            confirmation_stage="ordinary",
            now=datetime.now(UTC),
        )
        if existing_ordinary is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "error": {
                        "code": "CONFIRMATION_REQUIRED",
                        "message": "Ordinary confirmation required first.",
                    }
                },
            )

    # Determine if this confirmation issues a usable placement token
    # Ordinary confirmation of high-value order does NOT issue usable token
    is_high_value_order = "high_value" in required_stages
    issues_token = not (stage == "ordinary" and is_high_value_order)

    # Deduplication: check for existing confirmation
    existing = find_existing_confirmation(
        session,
        user_id=user_id,
        cart_id=cart.id,
        cart_version=cart.version,
        cart_snapshot_hash=preview.cart_snapshot_hash,
        cart_total=preview.total,
        confirmation_stage=stage,
        now=datetime.now(UTC),
    )

    settings = get_settings()
    expires_at = datetime.now(UTC) + timedelta(seconds=settings.confirmation_ttl_seconds)

    if existing is not None:
        # Reuse existing
        conf = existing
        # Update expires_at? Keep original. Use existing expires_at.
        expires_at = conf.expires_at
    else:
        conf = create_confirmation(
            session,
            user_id=user_id,
            cart_id=cart.id,
            cart_version=cart.version,
            cart_total=preview.total,
            cart_snapshot_hash=preview.cart_snapshot_hash,
            confirmation_stage=stage,
            expires_at=expires_at,
            preview_id=preview.id,
        )

    # Determine next stage
    next_stage = None
    if stage == "ordinary" and is_high_value_order:
        next_stage = "high_value"

    # confirmation_token: only if issues_token
    token = conf.id if issues_token else None

    session.commit()

    return ConfirmResponse(
        status="confirmed",
        confirmation_token=token,
        next_stage=next_stage,
        expires_at=conf.expires_at,
    )


# ============================================================
# Order placement
# ============================================================


def place_order_service(session: Session, user_id: UUID, confirmation_token: UUID) -> OrderResponse:
    # Lock cart and profile
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail={"error": {"code": "user_not_found"}}
        )

    profile = session.get(Profile, user_id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail={"error": {"code": "profile_not_found"}}
        )

    # Lock profile row
    session.execute(__import__("sqlalchemy").text("SELECT 1"))  # noop
    from sqlalchemy import select as sa_select

    # Lock user's profile
    locked_profile = session.execute(
        sa_select(Profile).where(Profile.user_id == user_id).with_for_update()
    ).scalar_one_or_none()
    if locked_profile is not None:
        profile = locked_profile

    conf = get_confirmation(session, confirmation_token, user_id)
    if conf is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": {"code": "CONFIRMATION_NOT_FOUND", "message": "Confirmation not found."}
            },
        )

    # Check not consumed
    if conf.consumed_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": {
                    "code": "CONFIRMATION_ALREADY_USED",
                    "message": "Confirmation already used.",
                }
            },
        )

    # Check not expired
    conf_expires = conf.expires_at
    if conf_expires.tzinfo is None:
        conf_expires = conf_expires.replace(tzinfo=UTC)
    if conf_expires < datetime.now(UTC):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": {"code": "CONFIRMATION_EXPIRED", "message": "Confirmation expired."}},
        )

    # Get cart
    cart = active_cart(session, user_id, lock=True)
    if cart is None or cart.id != conf.cart_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": {"code": "CART_NOT_FOUND", "message": "Cart not found."}},
        )

    # Validate cart version
    if cart.version != conf.cart_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": {"code": "CONFIRMATION_STALE", "message": "Cart version changed."}},
        )

    # Validate snapshot hash
    current_hash = _snapshot_hash(session, cart)
    if current_hash != conf.cart_snapshot_hash:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": {
                    "code": "CONFIRMATION_SNAPSHOT_MISMATCH",
                    "message": "Cart snapshot changed.",
                }
            },
        )

    # Validate total
    current_total = _cart_subtotal(session, cart.id)
    if current_total != conf.cart_total:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": {"code": "CONFIRMATION_TOTAL_MISMATCH", "message": "Cart total changed."}
            },
        )

    # Validate stage: high-value orders require high_value confirmation
    required_stage = required_confirmation_stage(current_total)
    if required_stage == "high_value" and conf.confirmation_stage != "high_value":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": {
                    "code": "ADDITIONAL_CONFIRMATION_REQUIRED",
                    "message": "High-value confirmation required.",
                }
            },
        )

    # Hard budget check
    if cart.hard_budget is not None and current_total > cart.hard_budget:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "error": {"code": "BUDGET_EXCEEDED", "message": "Cart total exceeds hard budget."}
            },
        )

    # Guardrail validation of cart
    restaurant = load_restaurant(session, cart.restaurant_id) if cart.restaurant_id else None
    result = _validate_cart(session, cart, profile, restaurant, require_nonempty=True)
    if not result.allowed:
        _guardrail_http(result)

    # Normalize naive datetimes from SQLite for guardrail validation
    if conf.expires_at.tzinfo is None:
        conf.expires_at = conf.expires_at.replace(tzinfo=UTC)
    if conf.consumed_at is not None and conf.consumed_at.tzinfo is None:
        conf.consumed_at = conf.consumed_at.replace(tzinfo=UTC)

    # Also validate confirmation via guardrails primitive
    from app.guardrails.confirmations import validate_confirmation as validate_conf_primitive

    vr = validate_conf_primitive(
        confirmation=conf,
        user_id=user_id,
        cart_id=cart.id,
        cart_user_id=user_id,
        cart_version=cart.version,
        cart_total=current_total,
        cart_snapshot_hash=current_hash,
        now=datetime.now(UTC),
    )
    if not vr.allowed:
        _guardrail_http(vr)

    # Consume confirmation atomically
    conf.consumed_at = datetime.now(UTC)

    # Mark cart ordered
    mark_ordered(cart)

    # Create order
    order_items_list = []
    for item in cart_items(session, cart.id):
        dish = session.get(Dish, item.dish_id)
        if dish is None:
            continue
        unit_price = Decimal(str(dish.price))
        order_items_list.append(
            {
                "dish_id": dish.id,
                "dish_name_snapshot": dish.name,
                "unit_price_snapshot": unit_price,
                "quantity": item.quantity,
            }
        )

    # Delivery estimate
    from app.core.config import get_settings
    from app.services.delivery import journey

    settings = get_settings()
    estimated_delivery = 0
    if (
        profile.latitude is not None
        and profile.longitude is not None
        and restaurant is not None
        and restaurant.is_open
    ):
        try:
            trip = journey(
                (profile.latitude, profile.longitude),
                (restaurant.lat, restaurant.lng),
                settings.delivery_road_factor,
                settings.delivery_speed_kmph,
            )
            max_prep = _max_prep(session, cart.id)
            estimated_delivery = trip.travel_minutes + max_prep
        except Exception:
            estimated_delivery = 0

    delivery_address = profile.address or ""

    order = create_order(
        session,
        user_id=user_id,
        restaurant_id=cart.restaurant_id or "",
        cart_id=cart.id,
        confirmation_id=conf.id,
        status="PLACED",
        total_amount=current_total,
        delivery_address=delivery_address,
        estimated_delivery_minutes=estimated_delivery,
        items=order_items_list,
    )

    session.commit()

    return OrderResponse(
        order_id=order.id,
        restaurant_id=order.restaurant_id,
        status=order.status,
        total=current_total,
        currency="INR",
        items=[
            OrderItemOut(
                dish_id=entry["dish_id"],
                dish_name_snapshot=entry["dish_name_snapshot"],
                unit_price_snapshot=entry["unit_price_snapshot"],
                quantity=entry["quantity"],
                line_total=entry["unit_price_snapshot"] * Decimal(entry["quantity"]),
            )
            for entry in order_items_list
        ],
        created_at=order.placed_at,
    )


# ============================================================
# Order retrieval
# ============================================================


def get_order_service(session: Session, user_id: UUID, order_id: UUID) -> OrderResponse:
    order = get_order(session, order_id, user_id)
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail={"error": {"code": "order_not_found"}}
        )

    items = order_items(session, order.id)
    restaurant = load_restaurant(session, order.restaurant_id)
    simulated_status = order_simulator.simulate_status(
        placed_at=order.placed_at, order=order, settings=get_settings()
    )
    return OrderResponse(
        order_id=order.id,
        restaurant_id=order.restaurant_id,
        restaurant_name=restaurant.name if restaurant else None,
        status=simulated_status,
        total=order.total_amount,
        currency="INR",
        items=[
            OrderItemOut(
                dish_id=oi.dish_id,
                dish_name_snapshot=oi.dish_name_snapshot,
                unit_price_snapshot=oi.unit_price_snapshot,
                quantity=oi.quantity,
                line_total=oi.unit_price_snapshot * Decimal(oi.quantity),
            )
            for oi in items
        ],
        created_at=order.placed_at,
    )


def list_orders_service(
    session: Session, user_id: UUID, page: int = 1, page_size: int = 20
) -> dict:
    offset = (page - 1) * page_size
    orders = list_orders(session, user_id, offset=offset, limit=page_size)
    total = count_orders(session, user_id)
    settings = get_settings()
    return {
        "items": [
            {
                "order_id": o.id,
                "restaurant_id": o.restaurant_id,
                "restaurant_name": (load_restaurant(session, o.restaurant_id).name if load_restaurant(session, o.restaurant_id) else None),
                "status": order_simulator.simulate_status(
                    placed_at=o.placed_at, order=o, settings=settings
                ),
                "total": o.total_amount,
                "currency": "INR",
                "created_at": o.placed_at,
            }
            for o in orders
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def get_order_tracking_service(
    session: Session,
    user_id: UUID,
    order_id: UUID,
    *,
    now=None,
    clock=None,
    settings=None,
    schedule=None,
):
    from app.services import order_simulator

    return order_simulator.track_order(
        session,
        user_id,
        order_id,
        now=now,
        clock=clock,
        settings=settings,
        schedule=schedule,
    )


# Aliases
track_order_service = get_order_tracking_service
order_tracking_service = get_order_tracking_service
