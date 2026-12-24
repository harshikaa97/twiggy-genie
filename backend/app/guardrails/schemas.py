from collections.abc import Iterable
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, computed_field


class Severity(StrEnum):
    blocking = "blocking"
    warning = "warning"


class ViolationCode(StrEnum):
    DIET_VIOLATION = "DIET_VIOLATION"
    ALLERGEN_CONFLICT = "ALLERGEN_CONFLICT"
    UNKNOWN_ALLERGEN_DATA = "UNKNOWN_ALLERGEN_DATA"
    INVALID_DIETARY_DATA = "INVALID_DIETARY_DATA"
    RESTAURANT_CLOSED = "RESTAURANT_CLOSED"
    CITY_MISMATCH = "CITY_MISMATCH"
    DISH_RESTAURANT_MISMATCH = "DISH_RESTAURANT_MISMATCH"
    INVALID_QUANTITY = "INVALID_QUANTITY"
    MIXED_RESTAURANT_CART = "MIXED_RESTAURANT_CART"
    CART_EMPTY = "CART_EMPTY"
    INVALID_AMOUNT = "INVALID_AMOUNT"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    RESOURCE_NOT_FOUND = "RESOURCE_NOT_FOUND"
    CART_NOT_FOUND = "CART_NOT_FOUND"
    CONFIRMATION_NOT_FOUND = "CONFIRMATION_NOT_FOUND"
    CONFIRMATION_REQUIRED = "CONFIRMATION_REQUIRED"
    CONFIRMATION_EXPIRED = "CONFIRMATION_EXPIRED"
    CONFIRMATION_ALREADY_USED = "CONFIRMATION_ALREADY_USED"
    CONFIRMATION_STALE = "CONFIRMATION_STALE"
    CONFIRMATION_SNAPSHOT_MISMATCH = "CONFIRMATION_SNAPSHOT_MISMATCH"
    CONFIRMATION_TOTAL_MISMATCH = "CONFIRMATION_TOTAL_MISMATCH"
    ADDITIONAL_CONFIRMATION_REQUIRED = "ADDITIONAL_CONFIRMATION_REQUIRED"


class Violation(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: ViolationCode
    severity: Severity = Severity.blocking
    message: str
    entity_type: str | None = None
    entity_id: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


def blocking(
    code: ViolationCode,
    message: str,
    *,
    entity_type: str | None = None,
    entity_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> Violation:
    return Violation(
        code=code,
        severity=Severity.blocking,
        message=message,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details or {},
    )


def warning(
    code: ViolationCode,
    message: str,
    *,
    entity_type: str | None = None,
    entity_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> Violation:
    return Violation(
        code=code,
        severity=Severity.warning,
        message=message,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details or {},
    )


class GuardrailResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    violations: list[Violation] = Field(default_factory=list)

    @computed_field
    @property
    def allowed(self) -> bool:
        return not any(v.severity is Severity.blocking for v in self.violations)

    @property
    def blocking(self) -> list[Violation]:
        return [v for v in self.violations if v.severity is Severity.blocking]

    @property
    def warnings(self) -> list[Violation]:
        return [v for v in self.violations if v.severity is Severity.warning]

    def codes(self) -> list[ViolationCode]:
        return [v.code for v in self.violations]


def make_result(violations: Iterable[Violation] = ()) -> GuardrailResult:
    return GuardrailResult(violations=list(violations))


class GuardrailBlocked(Exception):
    """Future services can raise this without adding private entity data."""

    def __init__(self, result: GuardrailResult):
        self.result = result
        codes = ",".join(sorted({v.code.value for v in result.blocking}))
        super().__init__(f"Blocked by guardrails: {codes}" if codes else "Blocked by guardrails")
