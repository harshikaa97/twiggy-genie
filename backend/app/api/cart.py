from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from app.api.accounts import DB, Identity
from app.schemas.commerce import (
    CartItemIn,
    CartItemUpdate,
    CartResponse,
    HardBudgetUpdate,
)
from app.services import commerce

router = APIRouter(prefix="/api")


def profile(db: DB, user: Identity):
    from app.services.accounts import current_profile

    return current_profile(db, user)


CurrentProfile = Annotated[object, Depends(profile)]


@router.get("/cart", response_model=CartResponse)
def get_cart(db: DB, user: Identity):
    return commerce.get_cart(db, user.id)


@router.post("/cart/items", response_model=CartResponse, status_code=201)
def add_cart_item(body: CartItemIn, db: DB, user: Identity):
    return commerce.add_cart_item(db, user.id, body.dish_id, body.quantity)


@router.patch("/cart/items/{item_id}", response_model=CartResponse)
def update_cart_item(item_id: UUID, body: CartItemUpdate, db: DB, user: Identity):
    return commerce.update_cart_item(db, user.id, item_id, body.quantity)


@router.delete("/cart/items/{item_id}", response_model=CartResponse)
def delete_cart_item(item_id: UUID, db: DB, user: Identity):
    return commerce.delete_cart_item(db, user.id, item_id)


@router.delete("/cart", response_model=CartResponse)
def clear_cart(db: DB, user: Identity):
    return commerce.clear_cart(db, user.id)


@router.put("/cart/budget", response_model=CartResponse)
def set_budget(body: HardBudgetUpdate, db: DB, user: Identity):
    return commerce.set_hard_budget(db, user.id, body.hard_budget)
