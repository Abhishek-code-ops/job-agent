"""Create the complete forward-compatible local schema.

Revision ID: 0001_phase1_schema
Revises:
"""
from alembic import op
from job_agent.db import metadata

revision = "0001_phase1_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    metadata.create_all(bind=op.get_bind())


def downgrade():
    metadata.drop_all(bind=op.get_bind())
