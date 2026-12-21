"""Allow a serving size to belong to a single source."""

from alembic import op
import sqlalchemy as sa


revision = "20261221_0061"
down_revision = "20261214_0060"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("categories", sa.Column("source_servings", sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table("catalog_variants") as batch:
        batch.add_column(sa.Column("source_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            "fk_catalog_variant_source", "item_sources", ["source_id"], ["id"], ondelete="SET NULL"
        )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS(SELECT 1 FROM catalog_variants WHERE source_id IS NOT NULL) "
                                   "OR EXISTS(SELECT 1 FROM categories WHERE source_servings)")):
        raise RuntimeError("Source-specific sizes must be reviewed before removing their source.")
    op.drop_column("categories", "source_servings")
    with op.batch_alter_table("catalog_variants") as batch:
        batch.drop_constraint("fk_catalog_variant_source", type_="foreignkey")
        batch.drop_column("source_id")
