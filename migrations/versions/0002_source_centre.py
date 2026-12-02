"""Add the source registry and discovery queue."""
from alembic import op
import sqlalchemy as sa

revision = "0002_source_centre"
down_revision = "0001_phase1_schema"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    existing = {column["name"] for column in inspector.get_columns("sources")}
    for name, typ, nullable in (
        ("country_coverage_json", sa.JSON(), True), ("job_categories_json", sa.JSON(), True),
        ("method", sa.String(40), True), ("login_needed", sa.Boolean(), True),
        ("apply_support", sa.String(30), True), ("last_successful_search", sa.DateTime(timezone=True), True),
        ("jobs_found", sa.Integer(), True), ("relevant_jobs", sa.Integer(), True),
        ("duplicates", sa.Integer(), True), ("last_error", sa.Text(), True),
        ("health", sa.String(30), True), ("discovery_status", sa.String(40), True),
        ("evidence_json", sa.JSON(), True),
    ):
        if name not in existing:
            op.add_column("sources", sa.Column(name, typ, nullable=nullable))
    if "source_discoveries" not in inspector.get_table_names():
        op.create_table(
        "source_discoveries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp()),
        sa.Column("url", sa.Text(), nullable=False, unique=True),
        sa.Column("domain", sa.String(240)),
        sa.Column("discovery_type", sa.String(40)),
        sa.Column("source_job_id", sa.Integer(), sa.ForeignKey("jobs.id")),
        sa.Column("approval_status", sa.String(30), nullable=False, server_default="pending"),
        sa.Column("evidence_json", sa.JSON()),
        )


def downgrade():
    op.drop_table("source_discoveries")
    for name in ("country_coverage_json", "job_categories_json", "method", "login_needed", "apply_support", "last_successful_search", "jobs_found", "relevant_jobs", "duplicates", "last_error", "health", "discovery_status", "evidence_json"):
        op.drop_column("sources", name)
