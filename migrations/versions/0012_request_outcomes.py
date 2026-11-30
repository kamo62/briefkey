"""Record execution timing and ambiguous upstream outcomes."""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"


def upgrade():
    op.add_column("agent_requests", sa.Column("started_at", sa.Integer()))
    op.add_column("agent_requests", sa.Column("finished_at", sa.Integer()))
    op.add_column("agent_requests", sa.Column("failure_reason", sa.String()))
    op.execute(
        """UPDATE agent_requests SET started_at = (
                SELECT MAX(occurred_at) FROM workspace_events
                WHERE request_id = agent_requests.id AND action = 'operation started'
            ) WHERE state IN ('executing', 'failed', 'succeeded')"""
    )
    op.execute(
        """UPDATE agent_requests SET failure_reason = 'legacy_failure' WHERE state = 'failed'"""
    )


def downgrade():
    op.drop_column("agent_requests", "failure_reason")
    op.drop_column("agent_requests", "finished_at")
    op.drop_column("agent_requests", "started_at")
