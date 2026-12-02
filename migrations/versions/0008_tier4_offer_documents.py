"""Link offer source and review drafts to local documents."""
from alembic import op
import sqlalchemy as sa

revision = "0008_tier4_offer_documents"
down_revision = "0007_tier3_project_details"
branch_labels = None
depends_on = None


def upgrade():
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("offers")}
    additions = [name for name in ("source_document_id", "negotiation_draft_document_id", "decision_draft_document_id") if name not in cols]
    if additions:
        with op.batch_alter_table("offers") as batch:
            for name in additions:
                batch.add_column(sa.Column(name, sa.Integer(), nullable=True))
                batch.create_foreign_key(f"fk_offers_{name}_documents", "documents", [name], ["id"])


def downgrade():
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("offers")}
    drops = [name for name in ("decision_draft_document_id", "negotiation_draft_document_id", "source_document_id") if name in cols]
    if drops:
        with op.batch_alter_table("offers") as batch:
            for name in drops:
                batch.drop_column(name)
