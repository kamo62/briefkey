"""Add membership and project activity for the checkout demo."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade():
    op.add_column("grants", sa.Column("actor", sa.String()))
    op.create_table("members", sa.Column("actor", sa.String(), primary_key=True))
    op.create_table(
        "activity",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("actor", sa.String(), nullable=False),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("subject", sa.String(), nullable=False),
        sa.Column("version", sa.String()),
        sa.Column("occurred_at", sa.Integer(), nullable=False),
    )


def downgrade():
    op.drop_table("activity")
    op.drop_table("members")
    op.drop_column("grants", "actor")
