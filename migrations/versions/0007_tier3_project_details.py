"""Add preserved user supplied freelance listing details."""
from alembic import op
import sqlalchemy as sa

revision = "0007_tier3_project_details"
down_revision = "0006_custom_cv_engine"
branch_labels = None
depends_on = None


def upgrade():
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("freelance_projects")}
    if "details_json" not in cols:
        op.add_column("freelance_projects", sa.Column("details_json", sa.JSON(), nullable=True))


def downgrade():
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("freelance_projects")}
    if "details_json" in cols:
        op.drop_column("freelance_projects", "details_json")
