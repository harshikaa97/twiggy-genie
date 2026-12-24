from uuid import UUID

from fastapi import APIRouter, Query

from app.api.accounts import DB, Identity
from app.schemas.commerce import (
    ConfirmRequest,
    ConfirmResponse,
    OrderPreviewResponse,
    OrderResponse,
    OrderTrackingResponse,
    PlaceOrderRequest,
)
from app.services import commerce

router = APIRouter(prefix="/api")


@router.post("/orders/preview", response_model=OrderPreviewResponse)
def preview(db: DB, user: Identity):
    return commerce.create_preview_service(db, user.id)


@router.post("/orders/confirm", response_model=ConfirmResponse)
def confirm(body: ConfirmRequest, db: DB, user: Identity):
    return commerce.confirm_order(db, user.id, body.preview_id, body.stage, body.confirmed)


@router.post("/orders", response_model=OrderResponse, status_code=201)
def place_order(body: PlaceOrderRequest, db: DB, user: Identity):
    return commerce.place_order_service(db, user.id, body.confirmation_token)


@router.get("/orders")
def list_orders(
    db: DB, user: Identity, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)
):
    return commerce.list_orders_service(db, user.id, page=page, page_size=page_size)


@router.get("/orders/{order_id}", response_model=OrderResponse)
def get_order(order_id: UUID, db: DB, user: Identity):
    return commerce.get_order_service(db, user.id, order_id)


@router.get("/orders/{order_id}/tracking", response_model=OrderTrackingResponse)
def get_order_tracking(order_id: UUID, db: DB, user: Identity):
    return commerce.get_order_tracking_service(db, user.id, order_id)
