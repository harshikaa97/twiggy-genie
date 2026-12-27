from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Order, OrderConfirmation, OrderItem, OrderPreview


def create_preview(
    session: Session,
    *,
    user_id: UUID,
    cart_id: UUID,
    cart_version: int,
    cart_snapshot_hash: str,
    subtotal,
    total,
    estimated_delivery_minutes: int,
    required_confirmation_stages: str,
    expires_at: datetime,
) -> OrderPreview:
    preview = OrderPreview(
        user_id=user_id,
        cart_id=cart_id,
        cart_version=cart_version,
        cart_snapshot_hash=cart_snapshot_hash,
        subtotal=subtotal,
        total=total,
        estimated_delivery_minutes=estimated_delivery_minutes,
        required_confirmation_stages=required_confirmation_stages,
        expires_at=expires_at,
    )
    session.add(preview)
    session.flush()
    return preview


def get_preview(session: Session, preview_id: UUID, user_id: UUID) -> OrderPreview | None:
    return session.scalar(
        select(OrderPreview).where(OrderPreview.id == preview_id, OrderPreview.user_id == user_id)
    )


def create_confirmation(
    session: Session,
    *,
    user_id: UUID,
    cart_id: UUID,
    cart_version: int,
    cart_total,
    cart_snapshot_hash: str,
    confirmation_stage: str,
    expires_at: datetime,
    preview_id: UUID | None = None,
) -> OrderConfirmation:
    conf = OrderConfirmation(
        user_id=user_id,
        cart_id=cart_id,
        cart_version=cart_version,
        cart_total=cart_total,
        cart_snapshot_hash=cart_snapshot_hash,
        confirmation_stage=confirmation_stage,
        expires_at=expires_at,
        preview_id=preview_id,
    )
    session.add(conf)
    session.flush()
    return conf


def get_confirmation(
    session: Session, confirmation_id: UUID, user_id: UUID
) -> OrderConfirmation | None:
    return session.scalar(
        select(OrderConfirmation).where(
            OrderConfirmation.id == confirmation_id, OrderConfirmation.user_id == user_id
        )
    )


def find_existing_confirmation(
    session: Session,
    *,
    user_id: UUID,
    cart_id: UUID,
    cart_version: int,
    cart_snapshot_hash: str,
    cart_total,
    confirmation_stage: str,
    now: datetime,
) -> OrderConfirmation | None:
    return session.scalar(
        select(OrderConfirmation).where(
            OrderConfirmation.user_id == user_id,
            OrderConfirmation.cart_id == cart_id,
            OrderConfirmation.cart_version == cart_version,
            OrderConfirmation.cart_snapshot_hash == cart_snapshot_hash,
            OrderConfirmation.cart_total == cart_total,
            OrderConfirmation.confirmation_stage == confirmation_stage,
            OrderConfirmation.consumed_at.is_(None),
            OrderConfirmation.expires_at > now,
        )
    )


def create_order(
    session: Session,
    *,
    user_id: UUID,
    restaurant_id: str,
    cart_id: UUID,
    confirmation_id: UUID,
    status: str,
    total_amount,
    delivery_address: str,
    estimated_delivery_minutes: int,
    items: list[dict],
) -> Order:
    order = Order(
        user_id=user_id,
        restaurant_id=restaurant_id,
        cart_id=cart_id,
        confirmation_id=confirmation_id,
        status=status,
        total_amount=total_amount,
        delivery_address=delivery_address,
        estimated_delivery_minutes=estimated_delivery_minutes,
    )
    session.add(order)
    session.flush()
    for entry in items:
        session.add(
            OrderItem(
                order_id=order.id,
                dish_id=entry["dish_id"],
                dish_name_snapshot=entry["dish_name_snapshot"],
                unit_price_snapshot=entry["unit_price_snapshot"],
                quantity=entry["quantity"],
            )
        )
    session.flush()
    return order


def get_order(session: Session, order_id: UUID, user_id: UUID) -> Order | None:
    return session.scalar(select(Order).where(Order.id == order_id, Order.user_id == user_id))


def list_orders(
    session: Session, user_id: UUID, *, offset: int = 0, limit: int = 20
) -> list[Order]:
    return list(
        session.scalars(
            select(Order)
            .where(Order.user_id == user_id)
            .order_by(Order.placed_at.desc())
            .offset(offset)
            .limit(limit)
        ).all()
    )


def count_orders(session: Session, user_id: UUID) -> int:
    from sqlalchemy import func

    return (
        session.scalar(select(func.count()).select_from(Order).where(Order.user_id == user_id)) or 0
    )


def order_items(session: Session, order_id: UUID) -> list[OrderItem]:
    return list(
        session.scalars(
            select(OrderItem).where(OrderItem.order_id == order_id).order_by(OrderItem.id)
        ).all()
    )
