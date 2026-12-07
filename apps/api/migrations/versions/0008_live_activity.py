"""live_activity_tokens

Revision ID: 0008
Revises: 0007
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "live_activity_tokens",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("token", sa.String(200), nullable=False),
        sa.Column("activity_key", sa.String(100), nullable=True),
        sa.Column("sent", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_live_activity_tokens"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_live_activity_tokens_user_id_users", ondelete="CASCADE"),
        sa.UniqueConstraint("token", name="uq_live_activity_tokens_token"),
        sa.CheckConstraint("kind IN ('start','update')", name="ck_live_activity_tokens_kind"),
    )
    op.create_index("ix_live_activity_tokens_user_id", "live_activity_tokens", ["user_id"])


def downgrade() -> None:
    op.drop_table("live_activity_tokens")
