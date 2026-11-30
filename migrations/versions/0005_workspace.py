"""Add projects, environments, credential versions and agent requests."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade():
    op.create_table(
        "projects",
        sa.Column("slug", sa.String(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
    )
    op.create_table(
        "environments",
        sa.Column("project", sa.String(), sa.ForeignKey("projects.slug"), primary_key=True),
        sa.Column("slug", sa.String(), primary_key=True),
    )
    op.create_table(
        "workspace_members",
        sa.Column("project", sa.String(), primary_key=True),
        sa.Column("environment", sa.String(), primary_key=True),
        sa.Column("actor", sa.String(), primary_key=True),
        sa.Column("can_reveal", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["project", "environment"], ["environments.project", "environments.slug"]),
    )
    op.create_table(
        "credential_versions",
        sa.Column("project", sa.String(), primary_key=True),
        sa.Column("environment", sa.String(), primary_key=True),
        sa.Column("alias", sa.String(), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(["project", "environment"], ["environments.project", "environments.slug"]),
    )
    op.create_table(
        "workspace_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project", sa.String(), nullable=False),
        sa.Column("environment", sa.String(), nullable=False),
        sa.Column("actor", sa.String(), nullable=False),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("subject", sa.String(), nullable=False),
        sa.Column("version", sa.Integer()),
        sa.Column("request_id", sa.String()),
        sa.Column("occurred_at", sa.Integer(), nullable=False),
    )
    op.create_index("ix_workspace_events_scope", "workspace_events", ["project", "environment", "id"])
    op.create_table(
        "agent_requests",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("project", sa.String(), nullable=False),
        sa.Column("environment", sa.String(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("expires_at", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["project", "environment"], ["environments.project", "environments.slug"]),
        sa.CheckConstraint("state IN ('pending','approved','denied','executing','succeeded','failed','revoked')"),
    )
    op.create_index("ix_agent_requests_scope", "agent_requests", ["project", "environment", "expires_at"])


def downgrade():
    op.drop_table("agent_requests")
    op.drop_table("workspace_events")
    op.drop_table("credential_versions")
    op.drop_table("workspace_members")
    op.drop_table("environments")
    op.drop_table("projects")
