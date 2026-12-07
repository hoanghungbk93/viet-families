from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditLog


def record_audit(
    session: AsyncSession,
    actor_id: int | None,
    action: str,
    target_type: str,
    target_id: int | None,
    data: dict,
) -> None:
    """Chỉ session.add; caller commit cùng transaction với hành động được ghi.
    `data` chỉ chứa id, tên trường, mã lý do; không chứa nội dung người dùng nhập (tên Nhà, số tiền, ngày...)."""
    session.add(AuditLog(actor_id=actor_id, action=action, target_type=target_type, target_id=target_id, data=data))
