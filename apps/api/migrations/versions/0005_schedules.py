"""schedules, schedule_exceptions

Revision ID: 0005
Revises: 0004
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "schedules",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("group_id", sa.BigInteger(), nullable=False),
        sa.Column("person_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("location", sa.String(200), nullable=True),
        sa.Column("weekday", sa.SmallInteger(), nullable=False),
        sa.Column("start_time", sa.Time(), nullable=False),
        sa.Column("end_time", sa.Time(), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("remind_minutes_before", sa.SmallInteger(), server_default=sa.text("15"), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_schedules"),
        sa.ForeignKeyConstraint(["group_id"], ["groups.id"], name="fk_schedules_group_id_groups", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["person_id"], ["people.id"], name="fk_schedules_person_id_people", ondelete="RESTRICT"
        ),
        sa.CheckConstraint("weekday BETWEEN 1 AND 7", name="weekday"),
        sa.CheckConstraint("end_time > start_time", name="time_order"),
        sa.CheckConstraint("valid_to IS NULL OR valid_to >= valid_from", name="valid_range"),
        sa.CheckConstraint("remind_minutes_before BETWEEN 0 AND 240", name="remind_minutes"),
    )
    op.create_index("ix_schedules_group_id", "schedules", ["group_id"])
    op.create_index("ix_schedules_person_id", "schedules", ["person_id"])
    op.create_table(
        "schedule_exceptions",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("schedule_id", sa.BigInteger(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("new_start", sa.Time(), nullable=True),
        sa.Column("new_end", sa.Time(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_schedule_exceptions"),
        sa.ForeignKeyConstraint(
            ["schedule_id"], ["schedules.id"], name="fk_schedule_exceptions_schedule_id_schedules", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("schedule_id", "date", name="uq_schedule_exceptions_schedule_date"),
        sa.CheckConstraint("kind IN ('cancel','move')", name="kind"),
        sa.CheckConstraint(
            "(kind = 'cancel' AND new_start IS NULL AND new_end IS NULL)"
            " OR (kind = 'move' AND new_start IS NOT NULL AND new_end IS NOT NULL AND new_end > new_start)",
            name="kind_times",
        ),
    )
    op.create_index("ix_schedule_exceptions_schedule_id", "schedule_exceptions", ["schedule_id"])


def downgrade() -> None:
    op.drop_table("schedule_exceptions")
    op.drop_table("schedules")
