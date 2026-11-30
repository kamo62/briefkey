"""Track local account disablement independently of membership."""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"


def upgrade():
    op.add_column("local_accounts", sa.Column("disabled_at", sa.Integer()))
    op.create_index("ix_workspace_members_actor", "workspace_members", ["actor", "project", "environment"])


def downgrade():
    op.execute("UPDATE local_accounts SET token_digest = 'disabled:' || id WHERE disabled_at IS NOT NULL")
    op.drop_index("ix_workspace_members_actor", table_name="workspace_members")
    op.drop_column("local_accounts", "disabled_at")
