"""Link activity to grants and preserve individual revocations."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"


def upgrade():
    op.add_column("grants", sa.Column("public_id", sa.String()))
    op.add_column("grants", sa.Column("revoked_at", sa.Integer()))
    op.add_column("activity", sa.Column("grant_id", sa.String()))
    op.create_index("ix_grants_public_id", "grants", ["public_id"], unique=True)
    op.execute("UPDATE grants SET revoked_at = 0 WHERE used_at IS NULL")


def downgrade():
    op.execute("DELETE FROM grants WHERE revoked_at IS NOT NULL")
    op.drop_index("ix_grants_public_id", table_name="grants")
    op.drop_column("activity", "grant_id")
    op.drop_column("grants", "revoked_at")
    op.drop_column("grants", "public_id")
