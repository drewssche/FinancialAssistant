"""Let income categories keep their reporting bucket independently of their group."""

import sqlalchemy as sa
from alembic import op

revision = "20261228_0063"
down_revision = "20261228_0062"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("categories", sa.Column("income_bucket", sa.String(16), nullable=True))


def downgrade():
    op.drop_column("categories", "income_bucket")
