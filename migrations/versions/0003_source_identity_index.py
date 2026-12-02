"""Enforce source URL uniqueness for upgraded Phase 1 databases."""
from alembic import op
import sqlalchemy as sa

revision = "0003_source_identity_index"
down_revision = "0002_source_centre"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    has_unique_url = any(index.get("unique") and index.get("column_names") == ["base_url"] for index in inspector.get_indexes("sources")) or any(item.get("column_names") == ["base_url"] for item in inspector.get_unique_constraints("sources"))
    if not has_unique_url:
        op.create_index("uq_sources_base_url", "sources", ["base_url"], unique=True)


def downgrade():
    if any(index.get("name") == "uq_sources_base_url" for index in sa.inspect(op.get_bind()).get_indexes("sources")):
        op.drop_index("uq_sources_base_url", table_name="sources")
