"""Deterministic order fulfilment simulator.

Statuses are derived at read time from the persisted ``placed_at`` timestamp and a
deterministic fulfilment schedule. Nothing is persisted, no background work runs
and no external service is contacted. Cancelled orders never progress.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models import Order, OrderStatus, Restaurant
from app.repositories.orders import get_order, order_items

LIFECYCLE_STATUSES: list[str] = [
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
]

TERMINAL_STATUSES: set[str] = {"DELIVERED", "CANCELLED"}

STAGE_FIELDS: tuple[str, ...] = (
    "placed_to_accepted_seconds",
    "accepted_to_preparing_seconds",
    "preparing_to_out_for_delivery_seconds",
    "out_for_delivery_to_delivered_seconds",
)


class SimulationConfigError(ValueError):
    """Raised when simulation timing configuration is invalid."""


class FulfilmentSchedule:
    """Validated, deterministic fulfilment stage timing."""

    def __init__(
        self,
        placed_to_accepted_seconds: int = 30,
        accepted_to_preparing_seconds: int = 30,
        preparing_to_out_for_delivery_seconds: int = 30,
        out_for_delivery_to_delivered_seconds: int = 30,
    ) -> None:
        values = {
            "placed_to_accepted_seconds": placed_to_accepted_seconds,
            "accepted_to_preparing_seconds": accepted_to_preparing_seconds,
            "preparing_to_out_for_delivery_seconds": preparing_to_out_for_delivery_seconds,
            "out_for_delivery_to_delivered_seconds": out_for_delivery_to_delivered_seconds,
        }
        for name, value in values.items():
            if isinstance(value, bool) or not isinstance(value, int):
                raise SimulationConfigError(f"{name} must be an integer")
            if value < 0:
                raise SimulationConfigError(f"{name} must not be negative")
            if value == 0:
                raise SimulationConfigError(f"{name} must be greater than zero")
        self.placed_to_accepted_seconds = int(placed_to_accepted_seconds)
        self.accepted_to_preparing_seconds = int(accepted_to_preparing_seconds)
        self.preparing_to_out_for_delivery_seconds = int(preparing_to_out_for_delivery_seconds)
        self.out_for_delivery_to_delivered_seconds = int(out_for_delivery_to_delivered_seconds)

    @property
    def durations(self) -> list[int]:
        return [
            self.placed_to_accepted_seconds,
            self.accepted_to_preparing_seconds,
            self.preparing_to_out_for_delivery_seconds,
            self.out_for_delivery_to_delivered_seconds,
        ]

    @property
    def thresholds(self) -> list[tuple[str, int]]:
        """Cumulative seconds after placement at which each stage becomes active."""
        cumulative = 0
        result: list[tuple[str, int]] = [(LIFECYCLE_STATUSES[0], 0)]
        for index, duration in enumerate(self.durations, start=1):
            cumulative += duration
            result.append((LIFECYCLE_STATUSES[index], cumulative))
        return result

    @classmethod
    def from_interval(cls, interval_seconds: int, demo_mode: bool = False) -> "FulfilmentSchedule":
        if isinstance(interval_seconds, bool) or not isinstance(interval_seconds, int):
            raise SimulationConfigError("interval_seconds must be an integer")
        if interval_seconds <= 0:
            raise SimulationConfigError("interval_seconds must be greater than zero")
        effective = 1 if demo_mode else interval_seconds
        if effective <= 0:
            raise SimulationConfigError("effective interval must be greater than zero")
        return cls(effective, effective, effective, effective)

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "FulfilmentSchedule":
        settings = settings or get_settings()
        demo_mode = bool(
            getattr(settings, "order_simulation_demo_mode", False)
            or getattr(settings, "order_simulation_fast_demo", False)
        )
        return cls.from_interval(
            int(settings.order_simulation_interval_seconds), demo_mode=demo_mode
        )

    def validate(self) -> None:
        # Re-run construction invariants.
        FulfilmentSchedule(
            self.placed_to_accepted_seconds,
            self.accepted_to_preparing_seconds,
            self.preparing_to_out_for_delivery_seconds,
            self.out_for_delivery_to_delivered_seconds,
        )


def validate_simulation_config(*args: Any, **kwargs: Any) -> FulfilmentSchedule:
    """Validate simulation timing and return a :class:`FulfilmentSchedule`.

    Accepts either keyword stage durations or ``interval_seconds``/``settings``.
    """
    if args and isinstance(args[0], Settings):
        return FulfilmentSchedule.from_settings(args[0])
    if "settings" in kwargs and kwargs.get("settings") is not None:
        return FulfilmentSchedule.from_settings(kwargs["settings"])
    if "interval_seconds" in kwargs:
        demo_mode = bool(kwargs.get("demo_mode", False))
        return FulfilmentSchedule.from_interval(
            int(kwargs["interval_seconds"]), demo_mode=demo_mode
        )
    # stage durations
    stage_kwargs = {k: kwargs[k] for k in STAGE_FIELDS if k in kwargs}
    if stage_kwargs:
        return FulfilmentSchedule(**stage_kwargs)
    # positional durations
    if args:
        return FulfilmentSchedule(*args)
    return FulfilmentSchedule()


validate_simulation_settings = validate_simulation_config
validate_simulation_timing = validate_simulation_config
validate_fulfilment_schedule = validate_simulation_config


def _normalize_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _resolve_now(now: datetime | None, clock: Any) -> datetime:
    if now is not None:
        normalized = _normalize_datetime(now)
        if normalized is None:
            raise ValueError("now must be a datetime")
        return normalized
    if clock is not None:
        if callable(clock):
            resolved = clock()
        else:
            resolved = clock
        normalized = _normalize_datetime(resolved)
        if normalized is None:
            raise ValueError("clock must return a datetime")
        return normalized
    return datetime.now(UTC)


def _resolve_schedule(
    schedule: FulfilmentSchedule | None, settings: Settings | None
) -> FulfilmentSchedule:
    if schedule is not None:
        if isinstance(schedule, FulfilmentSchedule):
            return schedule
        if isinstance(schedule, dict):
            return FulfilmentSchedule(**{k: v for k, v in schedule.items() if k in STAGE_FIELDS})
        # try from settings-like
        if hasattr(schedule, "order_simulation_interval_seconds"):
            return FulfilmentSchedule.from_settings(schedule)
        return FulfilmentSchedule()
    if settings is not None:
        return FulfilmentSchedule.from_settings(settings)
    return FulfilmentSchedule.from_settings(get_settings())


def simulate_status(
    placed_at: datetime | None = None,
    *,
    now: datetime | None = None,
    clock: Any = None,
    schedule: FulfilmentSchedule | None = None,
    settings: Settings | None = None,
    order: Order | None = None,
    current_status: str | None = None,
) -> str:
    """Derive the current simulated status for an order."""
    if order is not None:
        if getattr(order, "status", None) == "CANCELLED":
            return "CANCELLED"
        if placed_at is None:
            placed_at = getattr(order, "placed_at", None)
        if current_status is None:
            current_status = getattr(order, "status", None)
    if current_status == "CANCELLED":
        return "CANCELLED"

    resolved_now = _resolve_now(now, clock)
    resolved_schedule = _resolve_schedule(schedule, settings)
    normalized_placed = _normalize_datetime(placed_at)

    if normalized_placed is None:
        return "PLACED"

    # Clock before placement: still placed.
    elapsed = (resolved_now - normalized_placed).total_seconds()
    if elapsed < 0:
        return "PLACED"

    result = LIFECYCLE_STATUSES[0]
    for status_name, threshold in resolved_schedule.thresholds:
        if elapsed >= threshold:
            result = status_name
        else:
            break
    # Never regress below a persisted terminal/advanced status? For simulation,
    # derived status is authoritative. But do not move cancelled.
    return result


def is_terminal(status_value: str | None) -> bool:
    return str(status_value).upper() in TERMINAL_STATUSES


def status_index(status_value: str | None) -> int:
    value = str(status_value).upper()
    if value in LIFECYCLE_STATUSES:
        return LIFECYCLE_STATUSES.index(value)
    return -1


def completed_stages(status_value: str | None) -> list[str]:
    value = str(status_value).upper()
    if value == "CANCELLED":
        return ["PLACED", "CANCELLED"]
    idx = status_index(value)
    if idx < 0:
        return []
    return list(LIFECYCLE_STATUSES[: idx + 1])


def remaining_stages(status_value: str | None) -> list[str]:
    value = str(status_value).upper()
    if value in TERMINAL_STATUSES:
        return []
    idx = status_index(value)
    if idx < 0:
        return list(LIFECYCLE_STATUSES)
    return list(LIFECYCLE_STATUSES[idx + 1 :])


class OrderTrackingResult(dict):
    """Dict-like tracking payload with attribute access."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def __setattr__(self, name: str, value: Any) -> None:
        self[name] = value


def status_timeline(
    placed_at: datetime | None,
    *,
    now: datetime | None = None,
    clock: Any = None,
    schedule: FulfilmentSchedule | None = None,
    settings: Settings | None = None,
    current_status: str | None = None,
) -> list[dict[str, Any]]:
    resolved_now = _resolve_now(now, clock)
    resolved_schedule = _resolve_schedule(schedule, settings)
    normalized_placed = _normalize_datetime(placed_at) or resolved_now
    entries: list[dict[str, Any]] = []
    for status_name, threshold in resolved_schedule.thresholds:
        stage_time = normalized_placed + timedelta(seconds=threshold)
        entries.append(
            {
                "status": status_name,
                "timestamp": stage_time,
                "at": stage_time,
                "completed": stage_time <= resolved_now,
            }
        )
    if current_status == "CANCELLED":
        cancelled_at = resolved_now
        entries.append(
            {
                "status": "CANCELLED",
                "timestamp": cancelled_at,
                "at": cancelled_at,
                "completed": True,
            }
        )
    return entries


def track_order(
    session: Session,
    user_id: Any,
    order_id: Any,
    *,
    now: datetime | None = None,
    clock: Any = None,
    settings: Settings | None = None,
    schedule: FulfilmentSchedule | None = None,
) -> OrderTrackingResult:
    settings = settings or get_settings()
    order = get_order(session, order_id, user_id)
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": {"code": "order_not_found"}},
        )

    resolved_schedule = _resolve_schedule(schedule, settings)
    resolved_now = _resolve_now(now, clock)
    placed_at = _normalize_datetime(order.placed_at) or resolved_now
    current = simulate_status(
        placed_at=placed_at,
        now=resolved_now,
        schedule=resolved_schedule,
        order=order,
    )
    terminal = is_terminal(current)
    estimated_minutes = int(getattr(order, "estimated_delivery_minutes", 0) or 0)
    estimated_delivery_at = (
        placed_at + timedelta(minutes=estimated_minutes) if estimated_minutes > 0 else None
    )

    items = order_items(session, order.id)
    restaurant = session.get(Restaurant, order.restaurant_id)

    timeline = status_timeline(
        placed_at,
        now=resolved_now,
        schedule=resolved_schedule,
        current_status=current,
    )
    completed = completed_stages(current)
    remaining = remaining_stages(current)

    result = OrderTrackingResult()
    result["order_id"] = order.id
    result["status"] = current
    result["current_status"] = current
    result["placed_at"] = placed_at
    result["order_placed_at"] = placed_at
    result["placement_timestamp"] = placed_at
    result["estimated_delivery_at"] = estimated_delivery_at
    result["estimated_delivery_timestamp"] = estimated_delivery_at
    result["estimated_delivery_minutes"] = estimated_minutes if estimated_minutes > 0 else None
    result["status_timeline"] = timeline
    result["timeline"] = timeline
    result["completed_stages"] = completed
    result["remaining_stages"] = remaining
    result["is_terminal"] = terminal
    result["terminal"] = terminal
    result["simulated"] = True
    result["tracking_simulated"] = True
    result["is_simulated"] = True
    result["indication_simulated"] = True
    # Extra context useful for MCP reuse.
    result["restaurant_id"] = order.restaurant_id
    result["total"] = order.total_amount
    result["currency"] = "INR"
    result["delivery_address"] = getattr(order, "delivery_address", None)
    result["restaurant_name"] = restaurant.name if restaurant else None
    result["items"] = [
        {
            "dish_id": item.dish_id,
            "dish_name_snapshot": item.dish_name_snapshot,
            "unit_price_snapshot": item.unit_price_snapshot,
            "quantity": item.quantity,
            "line_total": item.unit_price_snapshot * item.quantity,
        }
        for item in items
    ]
    return result


# Aliases for service naming variants.
def get_tracking(*args: Any, **kwargs: Any) -> OrderTrackingResult:
    return track_order(*args, **kwargs)


def get_order_tracking(*args: Any, **kwargs: Any) -> OrderTrackingResult:
    return track_order(*args, **kwargs)


def order_tracking(*args: Any, **kwargs: Any) -> OrderTrackingResult:
    return track_order(*args, **kwargs)


def get_order_tracking_service(*args: Any, **kwargs: Any) -> OrderTrackingResult:
    return track_order(*args, **kwargs)


def track_order_service(*args: Any, **kwargs: Any) -> OrderTrackingResult:
    return track_order(*args, **kwargs)


__all__ = [
    "LIFECYCLE_STATUSES",
    "TERMINAL_STATUSES",
    "FulfilmentSchedule",
    "SimulationConfigError",
    "validate_simulation_config",
    "validate_simulation_settings",
    "validate_simulation_timing",
    "validate_fulfilment_schedule",
    "simulate_status",
    "is_terminal",
    "status_index",
    "completed_stages",
    "remaining_stages",
    "status_timeline",
    "OrderTrackingResult",
    "track_order",
    "get_tracking",
    "get_order_tracking",
    "order_tracking",
    "get_order_tracking_service",
    "track_order_service",
    "OrderStatus",
]
