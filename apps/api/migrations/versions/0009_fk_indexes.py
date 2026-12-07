"""index cho khoá ngoại hay bị quét khi xoá user/token và cho việc dọn nhật ký; bỏ index trùng của memberships

Revision ID: 0009
Revises: 0008
"""
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

_INDEXES = [
    ("ix_refresh_tokens_replaced_by_id", "refresh_tokens", "replaced_by_id"),
    ("ix_expenses_created_by", "expenses", "created_by"),
    ("ix_invites_created_by", "invites", "created_by"),
    ("ix_groups_created_by", "groups", "created_by"),
    ("ix_people_linked_user_id", "people", "linked_user_id"),
    ("ix_audit_log_at", "audit_log", "at"),  # dọn nhật ký quá 12 tháng
]


def upgrade() -> None:
    for name, table, column in _INDEXES:
        op.create_index(name, table, [column])
    # uq_memberships_group_user (group_id, user_id) đã phủ mọi truy vấn theo group_id.
    op.drop_index("ix_memberships_group_id", table_name="memberships")


def downgrade() -> None:
    op.create_index("ix_memberships_group_id", "memberships", ["group_id"])
    for name, table, _ in reversed(_INDEXES):
        op.drop_index(name, table_name=table)
