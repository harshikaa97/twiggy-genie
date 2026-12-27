from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Cart, CartItem, Dish, Restaurant


def active_cart(session: Session, user_id: UUID, *, lock: bool = False) -> Cart | None:
    stmt = select(Cart).where(Cart.user_id == user_id, Cart.status == "active")
    if lock:
        stmt = stmt.with_for_update()
    return session.scalar(stmt)


def get_or_create_active_cart(session: Session, user_id: UUID) -> Cart:
    cart = active_cart(session, user_id)
    if cart is None:
        candidate = Cart(user_id=user_id, status="active", version=1)
        try:
            # Let the partial unique index arbitrate concurrent creators while
            # preserving the caller's transaction after a losing insert.
            with session.begin_nested():
                session.add(candidate)
                session.flush()
            cart = candidate
        except IntegrityError:
            cart = active_cart(session, user_id)
            if cart is None:
                raise
    return cart


def cart_items(session: Session, cart_id: UUID) -> list[CartItem]:
    return list(
        session.scalars(
            select(CartItem).where(CartItem.cart_id == cart_id).order_by(CartItem.id)
        ).all()
    )


def item_by_id(session: Session, item_id: UUID) -> CartItem | None:
    return session.get(CartItem, item_id)


def item_for_dish(session: Session, cart_id: UUID, dish_id: str) -> CartItem | None:
    return session.scalar(
        select(CartItem).where(CartItem.cart_id == cart_id, CartItem.dish_id == dish_id)
    )


def add_item(session: Session, cart: Cart, dish_id: str, quantity: int) -> CartItem:
    existing = item_for_dish(session, cart.id, dish_id)
    if existing is not None:
        existing.quantity = quantity
        return existing
    item = CartItem(cart_id=cart.id, dish_id=dish_id, quantity=quantity)
    session.add(item)
    session.flush()
    return item


def update_item_quantity(session: Session, item_id: UUID, quantity: int) -> CartItem | None:
    item = session.get(CartItem, item_id)
    if item is None:
        return None
    item.quantity = quantity
    return item


def remove_item(session: Session, item_id: UUID) -> bool:
    item = session.get(CartItem, item_id)
    if item is None:
        return False
    session.delete(item)
    return True


def clear_items(session: Session, cart_id: UUID) -> None:
    for item in cart_items(session, cart_id):
        session.delete(item)


def set_restaurant(session: Session, cart: Cart, restaurant_id: str | None) -> None:
    cart.restaurant_id = restaurant_id


def bump_version(cart: Cart) -> None:
    cart.version += 1


def mark_ordered(cart: Cart) -> None:
    cart.status = "ordered"


def load_dish(session: Session, dish_id: str) -> Dish | None:
    return session.get(Dish, dish_id)


def load_restaurant(session: Session, restaurant_id: str) -> Restaurant | None:
    return session.get(Restaurant, restaurant_id)
