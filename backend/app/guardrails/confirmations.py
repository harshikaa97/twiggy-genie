from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

from app.core.config import Settings
from app.guardrails import ownership
from app.guardrails.money import MoneyError, parse_money
from app.guardrails.schemas import (
    GuardrailResult,
    Violation,
    ViolationCode,
    blocking,
    make_result,
)

HIGH_VALUE_THRESHOLD = Decimal("2000")
ORDINARY_STAGE = "ordinary"
HIGH_VALUE_STAGE = "high_value"
VALID_STAGES = frozenset({ORDINARY_STAGE, HIGH_VALUE_STAGE})


class ConfirmationLike(Protocol):
    user_id: UUID
    cart_id: UUID
    cart_version: int
    cart_total: Decimal
    cart_snapshot_hash: str
    confirmation_stage: str
    expires_at: datetime
    consumed_at: datetime | None


def utc_now() -> datetime:
    return datetime.now(UTC)


def as_utc(value: Any) -> datetime | None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        return None
    return value.astimezone(UTC)


def required_confirmation_stage(total) -> str:
    amount = parse_money(total)
    return HIGH_VALUE_STAGE if amount > HIGH_VALUE_THRESHOLD else ORDINARY_STAGE


def expiry_from_ttl(now: datetime, ttl_seconds: int) -> datetime:
    current = as_utc(now)
    if current is None:
        raise ValueError("now must be timezone-aware")
    if type(ttl_seconds) is not int or ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be a positive integer")
    return current + timedelta(seconds=ttl_seconds)


def confirmation_expiry(now: datetime, settings: Settings) -> datetime:
    """Use the configured confirmation TTL for future confirmation issuance."""
    return expiry_from_ttl(now, settings.confirmation_ttl_seconds)


def validate_confirmation(
    *,
    confirmation: ConfirmationLike | None,
    user_id,
    cart_id,
    cart_user_id,
    cart_version,
    cart_total,
    cart_snapshot_hash,
    now: datetime | None = None,
) -> GuardrailResult:
    """Validate confirmation state without issuing, consuming or locking rows.

    Atomic replay protection and concurrency control are D1.7 responsibilities.
    """
    if now is None:
        current = utc_now()
    else:
        current = as_utc(now)
        if current is None:
            raise ValueError("now must be timezone-aware")

    cart_ownership = ownership.cart_ownership_violations(cart_user_id, user_id)
    if cart_ownership:
        return make_result(cart_ownership)

    if confirmation is None:
        return make_result(
            [
                blocking(
                    ViolationCode.CONFIRMATION_REQUIRED,
                    "A confirmation is required before order placement.",
                    entity_type="confirmation",
                )
            ]
        )

    if not ownership.same_identity(getattr(confirmation, "user_id", None), user_id):
        return make_result(ownership.confirmation_ownership_violations(None, user_id))

    if not ownership.same_identity(getattr(confirmation, "cart_id", None), cart_id):
        return make_result(ownership.confirmation_ownership_violations(None, user_id))

    violations: list[Violation] = []

    if getattr(confirmation, "consumed_at", None) is not None:
        violations.append(
            blocking(
                ViolationCode.CONFIRMATION_ALREADY_USED,
                "Confirmation has already been consumed.",
                entity_type="confirmation",
            )
        )

    expires_at = as_utc(getattr(confirmation, "expires_at", None))
    if expires_at is None or expires_at <= current:
        violations.append(
            blocking(
                ViolationCode.CONFIRMATION_EXPIRED,
                "Confirmation is missing a valid timezone-aware expiry or has expired.",
                entity_type="confirmation",
                details={"field": "expires_at"},
            )
        )

    confirmed_version = getattr(confirmation, "cart_version", None)
    if (
        type(cart_version) is not int
        or cart_version <= 0
        or type(confirmed_version) is not int
        or confirmed_version != cart_version
    ):
        violations.append(
            blocking(
                ViolationCode.CONFIRMATION_STALE,
                "Confirmation does not match the current cart version.",
                entity_type="confirmation",
                details={"field": "cart_version"},
            )
        )

    confirmed_hash = getattr(confirmation, "cart_snapshot_hash", None)
    if (
        not isinstance(cart_snapshot_hash, str)
        or not cart_snapshot_hash
        or not isinstance(confirmed_hash, str)
        or confirmed_hash != cart_snapshot_hash
    ):
        violations.append(
            blocking(
                ViolationCode.CONFIRMATION_SNAPSHOT_MISMATCH,
                "Confirmation does not match the current cart snapshot.",
                entity_type="confirmation",
                details={"field": "cart_snapshot_hash"},
            )
        )

    server_total = None
    try:
        server_total = parse_money(cart_total)
    except MoneyError:
        violations.append(
            blocking(
                ViolationCode.INVALID_AMOUNT,
                "Cart total is missing or invalid.",
                entity_type="confirmation",
                details={"field": "cart_total"},
            )
        )
    confirmed_total = None
    try:
        confirmed_total = parse_money(getattr(confirmation, "cart_total", None))
    except MoneyError:
        violations.append(
            blocking(
                ViolationCode.INVALID_AMOUNT,
                "Confirmation total is missing or invalid.",
                entity_type="confirmation",
                details={"field": "confirmed_total"},
            )
        )
    if server_total is not None and confirmed_total is not None and server_total != confirmed_total:
        violations.append(
            blocking(
                ViolationCode.CONFIRMATION_TOTAL_MISMATCH,
                "Confirmation total does not match the current server-calculated cart total.",
                entity_type="confirmation",
                details={"field": "cart_total"},
            )
        )

    stage = getattr(confirmation, "confirmation_stage", None)
    if stage not in VALID_STAGES:
        violations.append(
            blocking(
                ViolationCode.CONFIRMATION_STALE,
                "Confirmation stage is missing or invalid.",
                entity_type="confirmation",
                details={"field": "confirmation_stage"},
            )
        )
    elif server_total is not None:
        required = required_confirmation_stage(server_total)
        if required == HIGH_VALUE_STAGE and stage != HIGH_VALUE_STAGE:
            violations.append(
                blocking(
                    ViolationCode.ADDITIONAL_CONFIRMATION_REQUIRED,
                    "Totals strictly above INR 2000 require an additional confirmation stage.",
                    entity_type="confirmation",
                    details={
                        "required_stage": HIGH_VALUE_STAGE,
                        "threshold": "2000.00",
                    },
                )
            )

    return make_result(violations)
