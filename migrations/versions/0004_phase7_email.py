"""Local Gmail inbox and approval-gated email outbox."""
from alembic import op
import sqlalchemy as sa

revision = "0004_phase7_email"
down_revision = "0003_source_identity_index"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    existing = set(inspector.get_table_names())
    if "email_outbox" not in existing:
        op.create_table(
            "email_outbox",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp()),
            sa.Column("message_kind", sa.String(30), nullable=False),
            sa.Column("job_id", sa.Integer(), sa.ForeignKey("jobs.id")),
            sa.Column("contact_id", sa.Integer(), sa.ForeignKey("contacts.id")),
            sa.Column("recipient_email", sa.String(320), nullable=False),
            sa.Column("recipient_name", sa.String(240)),
            sa.Column("company_key", sa.String(240)),
            sa.Column("role_key", sa.String(500)),
            sa.Column("company_role_key", sa.String(800), unique=True),
            sa.Column("dedupe_key", sa.String(700), nullable=False, unique=True),
            sa.Column("subject", sa.Text(), nullable=False),
            sa.Column("body", sa.Text(), nullable=False),
            sa.Column("status", sa.String(40), nullable=False),
            sa.Column("gmail_draft_id", sa.String(240)),
            sa.Column("gmail_message_id", sa.String(240)),
            sa.Column("gmail_thread_id", sa.String(240)),
            sa.Column("parent_email_id", sa.Integer(), sa.ForeignKey("email_outbox.id")),
            sa.Column("source_contact_url", sa.Text()),
            sa.Column("follow_up_due_at", sa.DateTime(timezone=True)),
            sa.Column("approved_at", sa.DateTime(timezone=True)),
            sa.Column("sent_at", sa.DateTime(timezone=True)),
            sa.Column("bounced_at", sa.DateTime(timezone=True)),
            sa.Column("replied_at", sa.DateTime(timezone=True)),
            sa.Column("word_count", sa.Integer()),
            sa.Column("provenance_json", sa.JSON()),
            sa.Column("last_error", sa.Text()),
        )
    if "do_not_contact" not in existing:
        op.create_table(
            "do_not_contact",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp()),
            sa.Column("email", sa.String(320), nullable=False, unique=True),
            sa.Column("reason", sa.String(80), nullable=False),
            sa.Column("evidence", sa.Text()),
        )
    if "email_inbox" not in existing:
        op.create_table(
            "email_inbox",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp()),
            sa.Column("provider_message_id", sa.String(240), nullable=False, unique=True),
            sa.Column("provider_thread_id", sa.String(240)),
            sa.Column("sender", sa.String(320)),
            sa.Column("recipients", sa.JSON()),
            sa.Column("subject", sa.Text()),
            sa.Column("received_at", sa.DateTime(timezone=True)),
            sa.Column("body_text", sa.Text()),
            sa.Column("classification", sa.String(40)),
            sa.Column("classification_confidence", sa.String(30)),
            sa.Column("reply_draft_id", sa.Integer(), sa.ForeignKey("email_outbox.id")),
            sa.Column("processed_at", sa.DateTime(timezone=True)),
        )


def downgrade():
    op.drop_table("email_inbox")
    op.drop_table("do_not_contact")
    op.drop_table("email_outbox")
