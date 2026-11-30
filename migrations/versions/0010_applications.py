"""Scope broker sessions to registered applications."""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"


def upgrade():
    op.create_table(
        "applications",
        sa.Column("project", sa.String(), primary_key=True),
        sa.Column("environment", sa.String(), primary_key=True),
        sa.Column("slug", sa.String(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("adapter", sa.String(), nullable=False),
        sa.Column("alias", sa.String(), nullable=False),
        sa.Column("disabled_at", sa.Integer()),
        sa.ForeignKeyConstraint(
            ["project", "environment", "alias"],
            ["credential_aliases.project", "credential_aliases.environment", "credential_aliases.alias"],
        ),
        sa.CheckConstraint("adapter IN ('payments', 'notifications')"),
        sa.CheckConstraint("slug != 'payments'"),
    )
    op.add_column("app_sessions", sa.Column("application", sa.String(), nullable=False, server_default="payments"))
    op.create_index(
        "ix_app_sessions_application", "app_sessions", ["project", "environment", "application", "expires_at"],
    )


def downgrade():
    op.execute("DELETE FROM app_sessions WHERE application != 'payments'")
    op.drop_index("ix_app_sessions_application", table_name="app_sessions")
    op.drop_column("app_sessions", "application")
    op.drop_table("applications")
