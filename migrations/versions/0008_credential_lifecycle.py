"""Add credential descriptions, retirement and version history metadata."""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"


def upgrade():
    op.add_column("credential_versions", sa.Column("created_at", sa.Integer()))
    op.add_column("credential_versions", sa.Column("restored_from", sa.Integer()))
    op.create_table(
        "credential_aliases",
        sa.Column("project", sa.String(), primary_key=True),
        sa.Column("environment", sa.String(), primary_key=True),
        sa.Column("alias", sa.String(), primary_key=True),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("retired_at", sa.Integer()),
        sa.ForeignKeyConstraint(["project", "environment"], ["environments.project", "environments.slug"]),
    )
    op.execute(
        """INSERT INTO credential_aliases (project, environment, alias, description)
           SELECT DISTINCT project, environment, alias, '' FROM credential_versions"""
    )


def downgrade():
    op.drop_table("credential_aliases")
    op.drop_column("credential_versions", "restored_from")
    op.drop_column("credential_versions", "created_at")
