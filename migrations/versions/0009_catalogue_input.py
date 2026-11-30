"""Bind catalogue approvals to the requested sandbox item."""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"


def upgrade():
    op.add_column("agent_requests", sa.Column("item", sa.String()))
    op.add_column("agent_requests", sa.Column("availability", sa.String()))
    op.execute("UPDATE agent_requests SET state = 'revoked' WHERE state IN ('pending', 'approved')")


def downgrade():
    op.execute("UPDATE agent_requests SET state = 'revoked' WHERE state IN ('pending', 'approved')")
    op.drop_column("agent_requests", "availability")
    op.drop_column("agent_requests", "item")
