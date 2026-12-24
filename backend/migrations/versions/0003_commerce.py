"""Add commerce hard budgets, previews and confirmation links."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003_commerce"
down_revision = "0002_profile_allergens"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "carts",
        sa.Column("hard_budget", sa.Numeric(precision=12, scale=2), nullable=True),
    )
    op.create_table(
        "order_previews",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("cart_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("cart_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("cart_snapshot_hash", sa.String(), nullable=False),
        sa.Column("subtotal", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("total", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("estimated_delivery_minutes", sa.Integer(), server_default="0", nullable=False),
        sa.Column("required_confirmation_stages", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("total >= 0", name="ck_order_previews_total"),
        sa.ForeignKeyConstraint(["cart_id"], ["carts.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.add_column(
        "order_confirmations",
        sa.Column("preview_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_order_confirmations_preview_id",
        "order_confirmations",
        "order_previews",
        ["preview_id"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_order_confirmations_preview_id", "order_confirmations", type_="foreignkey"
    )
    op.drop_column("order_confirmations", "preview_id")
    op.drop_table("order_previews")
    op.drop_column("carts", "hard_budget")
