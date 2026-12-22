"""Restrict profile allergens to canonical non-null tokens."""

from alembic import op

revision = "0002_profile_allergens"
down_revision = "0001_foundation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_profiles_allergen_tokens",
        "profiles",
        "allergens <@ ARRAY['dairy','egg','gluten','peanut','shellfish','soy','tree_nut']::text[] "
        "AND array_position(allergens, NULL) IS NULL",
    )


def downgrade() -> None:
    op.drop_constraint("ck_profiles_allergen_tokens", "profiles", type_="check")
