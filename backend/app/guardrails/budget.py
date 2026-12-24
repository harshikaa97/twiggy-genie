from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from app.guardrails.money import MoneyError, parse_money
from app.guardrails.schemas import (
    GuardrailResult,
    Violation,
    ViolationCode,
    blocking,
    make_result,
    warning,
)


class BudgetType(StrEnum):
    profile_default = "profile_default"
    hard = "hard"


class BudgetEvaluation(BaseModel):
    model_config = ConfigDict(frozen=True)

    total: Decimal | None
    applicable_budget: Decimal | None
    budget_type: BudgetType | None
    exceeded: bool
    amount_over: Decimal
    result: GuardrailResult


def evaluate_budget(
    total,
    *,
    profile_default_budget=None,
    hard_budget=None,
) -> BudgetEvaluation:
    """Evaluate a server-calculated total against soft and/or hard budgets.

    The profile default budget is a recommendation and only produces a warning.
    An explicit hard budget is binding and produces a blocking violation. Hard
    budgets must be persisted or carried through the checkout workflow by D1.7;
    this primitive does not enforce constraints across requests by itself.
    """
    violations: list[Violation] = []
    parsed_total = None
    try:
        parsed_total = parse_money(total)
    except MoneyError:
        violations.append(
            blocking(
                ViolationCode.INVALID_AMOUNT,
                "Cart total is missing or invalid.",
                entity_type="budget",
                details={"field": "total"},
            )
        )

    soft = None
    if profile_default_budget is not None:
        try:
            soft = parse_money(profile_default_budget)
        except MoneyError:
            violations.append(
                blocking(
                    ViolationCode.INVALID_AMOUNT,
                    "Profile default budget is invalid.",
                    entity_type="budget",
                    details={"field": "profile_default_budget"},
                )
            )

    hard = None
    if hard_budget is not None:
        try:
            hard = parse_money(hard_budget)
        except MoneyError:
            violations.append(
                blocking(
                    ViolationCode.INVALID_AMOUNT,
                    "Hard budget is invalid.",
                    entity_type="budget",
                    details={"field": "hard_budget"},
                )
            )

    exceeded = False
    amount_over = Decimal("0")
    applicable = None
    budget_type = None

    if parsed_total is not None:
        if soft is not None:
            soft_over = max(Decimal("0"), parsed_total - soft)
            if soft_over > 0:
                violations.append(
                    warning(
                        ViolationCode.BUDGET_EXCEEDED,
                        "Cart total exceeds the profile default budget recommendation.",
                        entity_type="budget",
                        details={
                            "budget_type": BudgetType.profile_default.value,
                            "budget": str(soft),
                            "amount_over": str(soft_over),
                        },
                    )
                )
        if hard is not None:
            hard_over = max(Decimal("0"), parsed_total - hard)
            if hard_over > 0:
                violations.append(
                    blocking(
                        ViolationCode.BUDGET_EXCEEDED,
                        "Cart total exceeds the explicit hard budget.",
                        entity_type="budget",
                        details={
                            "budget_type": BudgetType.hard.value,
                            "budget": str(hard),
                            "amount_over": str(hard_over),
                        },
                    )
                )
        if hard is not None:
            applicable = hard
            budget_type = BudgetType.hard
            exceeded = parsed_total > hard
            amount_over = max(Decimal("0"), parsed_total - hard)
        elif soft is not None:
            applicable = soft
            budget_type = BudgetType.profile_default
            exceeded = parsed_total > soft
            amount_over = max(Decimal("0"), parsed_total - soft)

    return BudgetEvaluation(
        total=parsed_total,
        applicable_budget=applicable,
        budget_type=budget_type,
        exceeded=exceeded,
        amount_over=amount_over,
        result=make_result(violations),
    )
