"""Allow an application to restrict broker access to named members."""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"


def upgrade():
    op.add_column("applications", sa.Column("restricted", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        "application_access",
        sa.Column("project", sa.String(), primary_key=True),
        sa.Column("environment", sa.String(), primary_key=True),
        sa.Column("application", sa.String(), primary_key=True),
        sa.Column("actor", sa.String(), primary_key=True),
        sa.ForeignKeyConstraint(
            ["project", "environment", "application"],
            ["applications.project", "applications.environment", "applications.slug"],
        ),
        sa.ForeignKeyConstraint(
            ["project", "environment", "actor"],
            ["workspace_members.project", "workspace_members.environment", "workspace_members.actor"],
            ondelete="CASCADE",
        ),
    )


def downgrade():
    op.execute(
        """UPDATE app_sessions SET revoked_at = 0 WHERE revoked_at IS NULL AND EXISTS (
             SELECT 1 FROM applications a WHERE a.project = app_sessions.project
             AND a.environment = app_sessions.environment AND a.slug = app_sessions.application
             AND a.restricted
           )"""
    )
    op.drop_table("application_access")
    op.drop_column("applications", "restricted")
