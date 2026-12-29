"""Store whole-receipt discounts and gift certificate payments in receipt currency."""

import sqlalchemy as sa
from alembic import op

revision = "20261229_0064"
down_revision = "20261228_0063"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("operations", sa.Column("receipt_adjustments", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("operations", "receipt_adjustments")
