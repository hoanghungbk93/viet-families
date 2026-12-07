"""device_tokens, reminder_prefs, reminder_deliveries

Revision ID: 0007
Revises: 0006
"""
import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "device_tokens",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("platform", sa.String(10), nullable=False),
        sa.Column("expo_token", sa.String(200), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_device_tokens"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_device_tokens_user_id_users", ondelete="CASCADE"),
        sa.UniqueConstraint("expo_token", name="uq_device_tokens_expo_token"),
        sa.CheckConstraint("platform IN ('ios','android')", name="ck_device_tokens_platform"),
    )
    op.create_index("ix_device_tokens_user_id", "device_tokens", ["user_id"])

    op.create_table(
        "reminder_prefs",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("group_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("person_id", sa.BigInteger(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_reminder_prefs"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_reminder_prefs_user_id_users", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["group_id"], ["groups.id"], name="fk_reminder_prefs_group_id_groups", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["person_id"], ["people.id"], name="fk_reminder_prefs_person_id_people", ondelete="CASCADE"),
        sa.UniqueConstraint(
            "user_id", "kind", "person_id", name="uq_reminder_prefs_user_kind_person", postgresql_nulls_not_distinct=True
        ),
        sa.CheckConstraint("kind IN ('class','anniversary','live_activity')", name="ck_reminder_prefs_kind"),
    )
    op.create_index("ix_reminder_prefs_group_id", "reminder_prefs", ["group_id"])
    op.create_index("ix_reminder_prefs_person_id", "reminder_prefs", ["person_id"])

    op.create_table(
        "reminder_deliveries",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("ref_id", sa.BigInteger(), nullable=False),
        sa.Column("occurs_on", sa.Date(), nullable=False),
        sa.Column("milestone", sa.String(10), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_reminder_deliveries"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_reminder_deliveries_user_id_users", ondelete="CASCADE"),
        sa.UniqueConstraint("user_id", "kind", "ref_id", "occurs_on", "milestone", name="uq_reminder_deliveries_key"),
    )
    op.create_index("ix_reminder_deliveries_occurs_on", "reminder_deliveries", ["occurs_on"])


def downgrade() -> None:
    op.drop_table("reminder_deliveries")
    op.drop_table("reminder_prefs")
    op.drop_table("device_tokens")
