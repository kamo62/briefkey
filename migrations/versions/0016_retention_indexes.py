"""Index expiry lookups for completed access artefacts."""

from alembic import op

revision = "0016"
down_revision = "0015"

INDEXES = {
    "grants": "expires_at",
    "app_sessions": "expires_at",
    "workspace_invites": "expires_at",
    "agent_requests": "expires_at",
}


def upgrade():
    for table, column in INDEXES.items():
        op.create_index(f"ix_{table}_retention", table, [column])


def downgrade():
    for table in INDEXES:
        op.drop_index(f"ix_{table}_retention", table_name=table)
