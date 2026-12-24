from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt


class CartItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dish_id: str
    quantity: StrictInt = Field(ge=1, le=50)


class CartItemUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quantity: StrictInt = Field(ge=1, le=50)


class CartItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    item_id: UUID
    dish_id: str
    name: str
    quantity: int
    unit_price: Decimal
    line_total: Decimal


class CartResponse(BaseModel):
    cart_id: UUID | None = None
    restaurant_id: str | None = None
    version: int = 1
    items: list[CartItemOut] = Field(default_factory=list)
    subtotal: Decimal = Decimal("0")
    total: Decimal = Decimal("0")
    hard_budget: Decimal | None = None
    warnings: list[str] = Field(default_factory=list)


class HardBudgetUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hard_budget: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)


class ViolationOut(BaseModel):
    code: str
    severity: str
    message: str
    entity_type: str | None = None
    entity_id: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class CartSnapshotItem(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: Decimal
    line_total: Decimal


class OrderPreviewResponse(BaseModel):
    preview_id: UUID
    cart_id: UUID
    cart_version: int
    items: list[CartSnapshotItem] = Field(default_factory=list)
    subtotal: Decimal
    total: Decimal
    currency: str = "INR"
    estimated_delivery_minutes: int | None = None
    required_confirmation_stages: list[str] = Field(default_factory=list)
    expires_at: datetime
    warnings: list[str] = Field(default_factory=list)


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preview_id: UUID
    stage: str
    confirmed: StrictBool


class ConfirmResponse(BaseModel):
    status: str
    confirmation_token: UUID | None = None
    next_stage: str | None = None
    expires_at: datetime | None = None


class PlaceOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_token: UUID


class OrderItemOut(BaseModel):
    dish_id: str
    dish_name_snapshot: str
    unit_price_snapshot: Decimal
    quantity: int
    line_total: Decimal


class OrderResponse(BaseModel):
    order_id: UUID
    restaurant_id: str
    status: str
    total: Decimal
    currency: str = "INR"
    items: list[OrderItemOut] = Field(default_factory=list)
    created_at: datetime
