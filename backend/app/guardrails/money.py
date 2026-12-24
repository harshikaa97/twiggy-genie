import math
from decimal import Decimal, InvalidOperation


class MoneyError(ValueError):
    pass


def parse_money(value) -> Decimal:
    """Return a finite, nonnegative Decimal, or raise MoneyError."""
    if value is None or isinstance(value, bool):
        raise MoneyError("Monetary value must be a finite nonnegative number.")
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise MoneyError("Monetary value must be finite.")
        amount = Decimal(str(value))
    elif isinstance(value, str):
        try:
            amount = Decimal(value.strip())
        except (InvalidOperation, ValueError):
            raise MoneyError("Monetary value is not a valid decimal.") from None
    else:
        raise MoneyError("Monetary value must be a finite nonnegative number.")
    if not amount.is_finite() or amount < 0:
        raise MoneyError("Monetary value must be finite and nonnegative.")
    return amount
