"""Store one-time local project invitations and individual developer identities."""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade():
    op.create_table(
        "local_accounts",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("display_name", sa.String(), nullable=False),
        sa.Column("token_digest", sa.String(), nullable=False, unique=True),
        sa.Column("created_at", sa.Integer(), nullable=False),
    )
    op.create_table(
        "workspace_invites",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("project", sa.String(), nullable=False),
        sa.Column("environment", sa.String(), nullable=False),
        sa.Column("display_name", sa.String(), nullable=False),
        sa.Column("token_digest", sa.String(), nullable=False, unique=True),
        sa.Column("can_reveal", sa.Boolean(), nullable=False),
        sa.Column("expires_at", sa.Integer(), nullable=False),
        sa.Column("accepted_by", sa.String(), sa.ForeignKey("local_accounts.id")),
        sa.Column("revoked_at", sa.Integer()),
        sa.ForeignKeyConstraint(["project", "environment"], ["environments.project", "environments.slug"]),
    )
    op.create_index("ix_workspace_invites_scope", "workspace_invites", ["project", "environment", "expires_at"])


def downgrade():
    op.execute("DELETE FROM workspace_members WHERE substr(actor, 1, 4) = 'dev_'")
    op.execute("DELETE FROM app_sessions WHERE substr(actor, 1, 4) = 'dev_'")
    op.drop_table("workspace_invites")
    op.drop_table("local_accounts")
