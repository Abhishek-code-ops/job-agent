"""Add provenance and review lifecycle for custom CVs."""
from alembic import op
import sqlalchemy as sa

revision = "0006_custom_cv_engine"
down_revision = "0005_email_reply_headers"
branch_labels = None
depends_on = None


def _columns(table):
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade():
    fact_columns = _columns("fact_bank")
    if "source_text" not in fact_columns:
        op.add_column("fact_bank", sa.Column("source_text", sa.Text()))
    if "fact_status" not in fact_columns:
        op.add_column("fact_bank", sa.Column("fact_status", sa.String(30), nullable=False, server_default="unverified"))
    op.execute("UPDATE fact_bank SET source_text = statement WHERE source_text IS NULL")
    op.execute("UPDATE fact_bank SET fact_status = CASE WHEN verification_state = 'confirmed' THEN 'verified' ELSE 'unverified' END")

    cv_columns = _columns("cvs")
    additions = (
        ("role_family", sa.String(160)),
        ("fact_ids_json", sa.JSON()),
        ("match_score", sa.Integer()),
        ("approval_status", sa.String(40), "pending approval"),
        ("verification_report_json", sa.JSON()),
        ("generated_at", sa.DateTime(timezone=True)),
    )
    for item in additions:
        name, typ = item[0], item[1]
        if name not in cv_columns:
            if len(item) == 3:
                op.add_column("cvs", sa.Column(name, typ, nullable=False, server_default=item[2]))
            else:
                op.add_column("cvs", sa.Column(name, typ))

    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "role_families" not in tables:
        op.create_table(
            "role_families",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp()),
            sa.Column("name", sa.String(160), nullable=False, unique=True),
            sa.Column("description", sa.Text()),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("base_cv_id", sa.Integer(), sa.ForeignKey("cvs.id")),
        )


def downgrade():
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "role_families" in tables:
        op.drop_table("role_families")
    cv_columns = _columns("cvs")
    for name in ("generated_at", "verification_report_json", "approval_status", "match_score", "fact_ids_json", "role_family"):
        if name in cv_columns:
            op.drop_column("cvs", name)
    fact_columns = _columns("fact_bank")
    for name in ("fact_status", "source_text"):
        if name in fact_columns:
            op.drop_column("fact_bank", name)
