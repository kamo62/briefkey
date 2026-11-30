"""Record the source of an explicitly promoted credential version."""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"


def upgrade():
    op.add_column("credential_versions", sa.Column("source_environment", sa.String()))
    op.add_column("credential_versions", sa.Column("source_alias", sa.String()))
    op.add_column("credential_versions", sa.Column("source_version", sa.Integer()))


def downgrade():
    op.drop_column("credential_versions", "source_version")
    op.drop_column("credential_versions", "source_alias")
    op.drop_column("credential_versions", "source_environment")
