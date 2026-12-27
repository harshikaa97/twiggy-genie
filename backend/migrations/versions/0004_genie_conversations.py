"""Persist authenticated Genie conversations."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004_genie_conversations"
down_revision = "0003_commerce"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "genie_conversations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_genie_conversations_user_id", "genie_conversations", ["user_id"])
    op.create_table(
        "genie_conversation_turns",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("messages", postgresql.JSONB(), nullable=False),
        sa.ForeignKeyConstraint(["conversation_id"], ["genie_conversations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("conversation_id", "sequence", name="uq_genie_conversation_turn"),
    )
    op.create_index("ix_genie_conversation_turns_conversation", "genie_conversation_turns", ["conversation_id", "sequence"])


def downgrade() -> None:
    op.drop_index("ix_genie_conversation_turns_conversation", table_name="genie_conversation_turns")
    op.drop_table("genie_conversation_turns")
    op.drop_index("ix_genie_conversations_user_id", table_name="genie_conversations")
    op.drop_table("genie_conversations")
