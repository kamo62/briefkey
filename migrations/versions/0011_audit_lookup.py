"""Index audit correlation and time-filtered exports."""

from alembic import op

revision = "0011"
down_revision = "0010"


def upgrade():
    op.create_index(
        "ix_workspace_events_request", "workspace_events", ["project", "environment", "request_id", "id"],
    )
    op.create_index(
        "ix_workspace_events_occurred", "workspace_events", ["project", "environment", "occurred_at"],
    )


def downgrade():
    op.drop_index("ix_workspace_events_occurred", table_name="workspace_events")
    op.drop_index("ix_workspace_events_request", table_name="workspace_events")
