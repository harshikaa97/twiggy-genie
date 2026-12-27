from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, validates


class Base(DeclarativeBase):
    pass


class OrderStatus(StrEnum):
    placed = "PLACED"
    accepted = "ACCEPTED"
    preparing = "PREPARING"
    out_for_delivery = "OUT_FOR_DELIVERY"
    delivered = "DELIVERED"
    cancelled = "CANCELLED"


class Diet(StrEnum):
    veg = "veg"
    jain = "jain"
    eggetarian = "eggetarian"
    nonveg = "nonveg"


class VegType(StrEnum):
    veg = "veg"
    egg = "egg"
    nonveg = "nonveg"


class Timestamps:
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()
    )


class User(Timestamps, Base):
    __tablename__ = "users"
    __table_args__ = (
        sa.CheckConstraint("email = lower(trim(email)) AND email <> ''", name="ck_users_email"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str]

    @validates("email")
    def normalize_email(self, key: str, value: str) -> str:
        return value.strip().lower()


class GenieConversation(Timestamps, Base):
    __tablename__ = "genie_conversations"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"), index=True)


class GenieConversationTurn(Base):
    __tablename__ = "genie_conversation_turns"
    __table_args__ = (
        sa.UniqueConstraint("conversation_id", "sequence", name="uq_genie_conversation_turn"),
        sa.Index("ix_genie_conversation_turns_conversation", "conversation_id", "sequence"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(
        sa.ForeignKey("genie_conversations.id", ondelete="CASCADE")
    )
    sequence: Mapped[int]
    messages: Mapped[list] = mapped_column(postgresql.JSONB)


class Profile(Timestamps, Base):
    __tablename__ = "profiles"
    __table_args__ = (
        sa.CheckConstraint(
            "allergens <@ ARRAY['dairy','egg','gluten','peanut','shellfish','soy','tree_nut']::text[] "
            "AND array_position(allergens, NULL) IS NULL",
            name="ck_profiles_allergen_tokens",
        ).ddl_if(dialect="postgresql"),
        sa.CheckConstraint("default_budget >= 0", name="ck_profiles_default_budget"),
        sa.CheckConstraint(
            "(latitude IS NULL) = (longitude IS NULL) AND latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180",
            name="ck_profiles_coordinates",
        ),
    )
    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id"), primary_key=True)
    name: Mapped[str]
    city: Mapped[str]
    address: Mapped[str | None]
    latitude: Mapped[float | None]
    longitude: Mapped[float | None]
    diet: Mapped[Diet] = mapped_column(
        sa.Enum(Diet, native_enum=False, create_constraint=True, name="profile_diet")
    )
    allergens: Mapped[list[str]] = mapped_column(
        sa.ARRAY(sa.Text).with_variant(sa.JSON(), "sqlite")
    )
    default_budget: Mapped[Decimal] = mapped_column(sa.Numeric(12, 2), server_default="500")


class Restaurant(Base):
    __tablename__ = "restaurants"
    __table_args__ = (
        sa.CheckConstraint(
            "lat BETWEEN -90 AND 90 AND lng BETWEEN -180 AND 180", name="ck_restaurants_coords"
        ),
        sa.CheckConstraint("rating BETWEEN 0 AND 5", name="ck_restaurants_rating"),
        sa.CheckConstraint("price_band BETWEEN 1 AND 4", name="ck_restaurants_band"),
        sa.Index("ix_restaurants_city_open", "city", "is_open"),
    )
    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    city: Mapped[str]
    cuisine: Mapped[str]
    description: Mapped[str]
    lat: Mapped[float]
    lng: Mapped[float]
    rating: Mapped[float]
    open_hours: Mapped[str]
    is_open: Mapped[bool]
    price_band: Mapped[int]


class Dish(Base):
    __tablename__ = "dishes"
    __table_args__ = (
        sa.CheckConstraint("price >= 0", name="ck_dishes_price"),
        sa.CheckConstraint("prep_minutes >= 0", name="ck_dishes_prep_minutes"),
        sa.CheckConstraint("spice_level BETWEEN 0 AND 5", name="ck_dishes_spice"),
        sa.CheckConstraint("rating BETWEEN 0 AND 5", name="ck_dishes_rating"),
        sa.CheckConstraint("NOT jain_friendly OR veg_type = 'veg'", name="ck_dishes_jain"),
        sa.Index("ix_dishes_diet", "veg_type", "jain_friendly"),
    )
    id: Mapped[str] = mapped_column(primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(sa.ForeignKey("restaurants.id"), index=True)
    name: Mapped[str]
    veg_type: Mapped[VegType] = mapped_column(
        sa.Enum(VegType, native_enum=False, create_constraint=True, name="dish_veg_type")
    )
    jain_friendly: Mapped[bool]
    spice_level: Mapped[int]
    price: Mapped[Decimal] = mapped_column(sa.Numeric(12, 2))
    prep_minutes: Mapped[int]
    rating: Mapped[float]


class DishAllergen(Base):
    __tablename__ = "dish_allergens"
    __table_args__ = (
        sa.CheckConstraint(
            "allergen IN ('dairy', 'egg', 'gluten', 'peanut', 'shellfish', 'soy', 'tree_nut')",
            name="ck_dish_allergens_token",
        ),
    )
    dish_id: Mapped[str] = mapped_column(sa.ForeignKey("dishes.id"), primary_key=True)
    allergen: Mapped[str] = mapped_column(primary_key=True)


class Cart(Timestamps, Base):
    __tablename__ = "carts"
    __table_args__ = (
        sa.CheckConstraint("version > 0", name="ck_carts_version"),
        sa.CheckConstraint("status IN ('active', 'ordered', 'abandoned')", name="ck_carts_status"),
        sa.Index(
            "uq_carts_active_user",
            "user_id",
            unique=True,
            postgresql_where=sa.text("status = 'active'"),
            sqlite_where=sa.text("status = 'active'"),
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id"))
    restaurant_id: Mapped[str | None] = mapped_column(sa.ForeignKey("restaurants.id"))
    version: Mapped[int] = mapped_column(server_default="1")
    status: Mapped[str] = mapped_column(server_default="active")
    hard_budget: Mapped[Decimal | None] = mapped_column(sa.Numeric(12, 2), nullable=True)


class CartItem(Base):
    __tablename__ = "cart_items"
    __table_args__ = (
        sa.CheckConstraint("quantity > 0", name="ck_cart_items_quantity"),
        sa.UniqueConstraint("cart_id", "dish_id", name="uq_cart_dish"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    cart_id: Mapped[UUID] = mapped_column(sa.ForeignKey("carts.id"))
    dish_id: Mapped[str] = mapped_column(sa.ForeignKey("dishes.id"))
    quantity: Mapped[int]


class OrderConfirmation(Base):
    __tablename__ = "order_confirmations"
    __table_args__ = (
        sa.CheckConstraint("cart_version > 0", name="ck_order_confirmations_cart_version"),
        sa.CheckConstraint("cart_total >= 0", name="ck_order_confirmations_cart_total"),
        sa.CheckConstraint(
            "confirmation_stage IN ('ordinary', 'high_value')", name="ck_order_confirmations_stage"
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id"))
    cart_id: Mapped[UUID] = mapped_column(sa.ForeignKey("carts.id"), index=True)
    cart_version: Mapped[int]
    cart_total: Mapped[Decimal] = mapped_column(sa.Numeric(12, 2))
    cart_snapshot_hash: Mapped[str]
    confirmation_stage: Mapped[str]
    preview_id: Mapped[UUID | None] = mapped_column(
        sa.ForeignKey("order_previews.id"), nullable=True
    )
    expires_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now()
    )


class Order(Timestamps, Base):
    __tablename__ = "orders"
    __table_args__ = (
        sa.CheckConstraint("total_amount >= 0", name="ck_orders_total_amount"),
        sa.CheckConstraint(
            "estimated_delivery_minutes >= 0", name="ck_orders_estimated_delivery_minutes"
        ),
        sa.CheckConstraint(
            "status IN ('PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED')",
            name="ck_orders_status",
        ),
        sa.Index("ix_orders_user_status", "user_id", "status"),
        sa.Index("ix_orders_status", "status"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id"))
    restaurant_id: Mapped[str] = mapped_column(sa.ForeignKey("restaurants.id"))
    cart_id: Mapped[UUID] = mapped_column(sa.ForeignKey("carts.id"), unique=True)
    confirmation_id: Mapped[UUID] = mapped_column(
        sa.ForeignKey("order_confirmations.id"), unique=True
    )
    status: Mapped[str]
    total_amount: Mapped[Decimal] = mapped_column(sa.Numeric(12, 2))
    delivery_address: Mapped[str]
    estimated_delivery_minutes: Mapped[int]
    placed_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now()
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class OrderPreview(
    Base,
):
    __tablename__ = "order_previews"
    __table_args__ = (sa.CheckConstraint("total >= 0", name="ck_order_previews_total"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id"))
    cart_id: Mapped[UUID] = mapped_column(sa.ForeignKey("carts.id"))
    cart_version: Mapped[int] = mapped_column(server_default="1")
    cart_snapshot_hash: Mapped[str]
    subtotal: Mapped[Decimal] = mapped_column(sa.Numeric(12, 2))
    total: Mapped[Decimal] = mapped_column(sa.Numeric(12, 2))
    estimated_delivery_minutes: Mapped[int] = mapped_column(server_default="0")
    required_confirmation_stages: Mapped[str] = mapped_column(
        sa.String(64)
    )  # JSON string: ["ordinary", "high_value"]
    expires_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now()
    )


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (
        sa.CheckConstraint("quantity > 0", name="ck_order_items_quantity"),
        sa.CheckConstraint("unit_price_snapshot >= 0", name="ck_order_items_unit_price_snapshot"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(sa.ForeignKey("orders.id"), index=True)
    dish_id: Mapped[str] = mapped_column(sa.ForeignKey("dishes.id"))
    dish_name_snapshot: Mapped[str]
    unit_price_snapshot: Mapped[Decimal] = mapped_column(sa.Numeric(12, 2))
    quantity: Mapped[int]
