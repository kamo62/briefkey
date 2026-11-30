"""Bind each grant to a single demo action."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade():
    op.add_column("grants", sa.Column("scope", sa.String(), nullable=False, server_default="status"))


def downgrade():
    op.drop_column("grants", "scope")
