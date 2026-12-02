"""Keep RFC reply headers to draft in the originating Gmail thread."""
from alembic import op
import sqlalchemy as sa

revision = "0005_email_reply_headers"
down_revision = "0004_phase7_email"
branch_labels = None
depends_on = None


def upgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("email_inbox")}
    if "message_id_header" not in columns:
        op.add_column("email_inbox", sa.Column("message_id_header", sa.Text()))
    if "references_header" not in columns:
        op.add_column("email_inbox", sa.Column("references_header", sa.Text()))


def downgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("email_inbox")}
    if "references_header" in columns:
        op.drop_column("email_inbox", "references_header")
    if "message_id_header" in columns:
        op.drop_column("email_inbox", "message_id_header")
