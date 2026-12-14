"""Separate receipt-backed receivables and extra cash from principal."""

from alembic import op
import sqlalchemy as sa

revision = "20261214_0060"
down_revision = "20261118_0059"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("debt_repayments", sa.Column(
        "extra_amount", sa.Numeric(14, 2), sa.CheckConstraint("extra_amount >= 0"),
        server_default="0", nullable=False,
    ))
    with op.batch_alter_table("debt_issuances") as batch:
        batch.add_column(sa.Column("receipt_operation_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("receipt_parts", sa.JSON(), nullable=True))
        batch.create_foreign_key("fk_issuance_receipt", "operations", ["receipt_operation_id"], ["id"])
        batch.create_index("ix_debt_issuances_receipt_operation_id", ["receipt_operation_id"])


def downgrade():
    if op.get_bind().scalar(sa.text("""
        SELECT EXISTS(SELECT 1 FROM debt_repayments WHERE extra_amount > 0)
            OR EXISTS(SELECT 1 FROM debt_issuances WHERE receipt_operation_id IS NOT NULL)
    """)):
        raise RuntimeError("Cannot drop recorded extra payments or receipt links")
    with op.batch_alter_table("debt_issuances") as batch:
        batch.drop_index("ix_debt_issuances_receipt_operation_id")
        batch.drop_constraint("fk_issuance_receipt", type_="foreignkey")
        batch.drop_column("receipt_parts")
        batch.drop_column("receipt_operation_id")
    op.drop_column("debt_repayments", "extra_amount")
