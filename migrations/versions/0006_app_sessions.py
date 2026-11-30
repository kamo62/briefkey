"""Persist revocable local application sessions."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade():
    op.create_table(
        "app_sessions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("digest", sa.String(), nullable=False, unique=True),
        sa.Column("project", sa.String(), nullable=False),
        sa.Column("environment", sa.String(), nullable=False),
        sa.Column("actor", sa.String(), nullable=False),
        sa.Column("expires_at", sa.Integer(), nullable=False),
        sa.Column("revoked_at", sa.Integer()),
        sa.ForeignKeyConstraint(["project", "environment"], ["environments.project", "environments.slug"]),
    )
    op.create_index(
        "ix_app_sessions_scope", "app_sessions", ["project", "environment", "expires_at"],
    )


def downgrade():
    op.drop_table("app_sessions")
