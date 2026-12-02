"""Add portal_profiles table for job-site profile connection tracking."""
from alembic import op
import sqlalchemy as sa

revision = "0009_portal_profiles"
down_revision = "0008_tier4_offer_documents"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "portal_profiles" not in tables:
        op.create_table(
            "portal_profiles",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp()),
            sa.Column("site_key", sa.String(120), nullable=False),
            sa.Column("display_name", sa.String(200), nullable=False),
            sa.Column("category", sa.String(40), nullable=False),
            sa.Column("tier", sa.String(10), nullable=False),
            sa.Column("portal_url", sa.Text(), nullable=False),
            sa.Column("profile_setup_url", sa.Text(), nullable=False),
            sa.Column("connection_state", sa.String(30), nullable=False, server_default="disconnected"),
            sa.Column("supports_assisted_fill", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("resume_document_id", sa.Integer(), nullable=True),
            sa.Column("profile_snapshot_hash", sa.String(64), nullable=True),
            sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("disconnected_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.UniqueConstraint("site_key", name="uq_portal_profiles_site_key"),
            sa.ForeignKeyConstraint(["resume_document_id"], ["documents.id"], name="fk_portal_profiles_resume_document_id"),
        )
    indexes = {idx["name"] for idx in sa.inspect(bind).get_indexes("portal_profiles")}
    if "ix_portal_profiles_category_tier" not in indexes:
        op.create_index("ix_portal_profiles_category_tier", "portal_profiles", ["category", "tier"], unique=False)


def downgrade():
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "portal_profiles" in tables:
        op.drop_table("portal_profiles")
