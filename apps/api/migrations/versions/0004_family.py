"""people, relationships

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "people",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("group_id", sa.BigInteger(), nullable=False),
        sa.Column("full_name", sa.String(120), nullable=False),
        sa.Column("gender", sa.String(10), nullable=True),
        sa.Column("birth_date", sa.Date(), nullable=True),
        sa.Column("is_deceased", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("death_lunar_day", sa.SmallInteger(), nullable=True),
        sa.Column("death_lunar_month", sa.SmallInteger(), nullable=True),
        sa.Column("death_lunar_year", sa.Integer(), nullable=True),
        sa.Column("death_is_leap_month", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("death_solar_date", sa.Date(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("linked_user_id", sa.BigInteger(), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_people"),
        sa.ForeignKeyConstraint(["group_id"], ["groups.id"], name="fk_people_group_id_groups", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["linked_user_id"], ["users.id"], name="fk_people_linked_user_id_users", ondelete="SET NULL"
        ),
        sa.CheckConstraint("gender IN ('male','female','other')", name="gender"),
        sa.CheckConstraint("death_lunar_day BETWEEN 1 AND 30", name="death_lunar_day"),
        sa.CheckConstraint("death_lunar_month BETWEEN 1 AND 12", name="death_lunar_month"),
    )
    op.create_index("ix_people_group_id", "people", ["group_id"])
    op.create_table(
        "relationships",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("group_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("a_person_id", sa.BigInteger(), nullable=False),
        sa.Column("b_person_id", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_relationships"),
        sa.ForeignKeyConstraint(
            ["group_id"], ["groups.id"], name="fk_relationships_group_id_groups", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["a_person_id"], ["people.id"], name="fk_relationships_a_person_id_people", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["b_person_id"], ["people.id"], name="fk_relationships_b_person_id_people", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("kind", "a_person_id", "b_person_id", name="uq_relationships_kind_a_b"),
        sa.CheckConstraint("a_person_id <> b_person_id", name="distinct_people"),
        sa.CheckConstraint("kind IN ('parent_child','spouse')", name="kind"),
    )
    op.create_index("ix_relationships_group_id", "relationships", ["group_id"])
    op.create_index("ix_relationships_a_person_id", "relationships", ["a_person_id"])
    op.create_index("ix_relationships_b_person_id", "relationships", ["b_person_id"])


def downgrade() -> None:
    op.drop_table("relationships")
    op.drop_table("people")
