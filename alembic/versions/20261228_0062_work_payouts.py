"""Separate unsized work payouts and preserve the actual currency of a repayment."""

import sqlalchemy as sa
from alembic import op


revision = "20261228_0062"
down_revision = "20261221_0061"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("debt_repayments", sa.Column("settlement", sa.JSON(none_as_null=True), nullable=True))
    op.create_table(
        "work_payouts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("period", sa.String(7)),
        sa.Column("vacation_start", sa.Date()),
        sa.Column("vacation_end", sa.Date()),
        sa.Column("scheduled_date", sa.Date()),
        sa.Column("operation_id", sa.Integer(), sa.ForeignKey("operations.id", ondelete="SET NULL"), unique=True),
        sa.UniqueConstraint("user_id", "period", name="uq_work_payout_period"),
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS(SELECT 1 FROM work_payouts) "
                                   "OR EXISTS(SELECT 1 FROM debt_repayments WHERE settlement IS NOT NULL)")):
        raise RuntimeError("Review the payouts and settlements before removing them.")
    op.drop_table("work_payouts")
    op.drop_column("debt_repayments", "settlement")
