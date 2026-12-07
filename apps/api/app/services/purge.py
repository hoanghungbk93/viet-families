"""Dọn dữ liệu cũ (worker gọi mỗi vòng).

- refresh_tokens: hết hạn quá 1 ngày, hoặc bị thu hồi quá 30 ngày. Token thu hồi gần đây được giữ để /auth/refresh
  còn phân biệt "gửi trùng trong 10 giây" với "dùng lại token đã xoay" (thu hồi cả family).
- reminder_deliveries: buổi/ngày giỗ đã qua hơn 60 ngày (chỉ cần để chống gửi trùng quanh ngày đó).
- audit_log: quá 12 tháng (khớp trang Quyền riêng tư).

Xoá theo lô và SKIP LOCKED: không chờ dòng đang bị request khác khoá (dòng đó để vòng sau).
"""

from datetime import datetime, timedelta

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timeutil import vn_today
from app.models import AuditLog, RefreshToken, ReminderDelivery

EXPIRED_KEEP = timedelta(days=1)
REVOKED_KEEP = timedelta(days=30)
DELIVERY_KEEP_DAYS = 60
AUDIT_KEEP = timedelta(days=365)
BATCH = 1000


async def _delete_batches(session: AsyncSession, model, *where) -> int:
    total = 0
    while True:
        ids = select(model.id).where(*where).limit(BATCH).with_for_update(skip_locked=True).scalar_subquery()
        n = (await session.execute(delete(model).where(model.id.in_(ids)))).rowcount
        await session.commit()
        total += n
        if n < BATCH:
            return total


async def purge_stale(session: AsyncSession, now: datetime) -> int:
    """Trả tổng số dòng đã xoá."""
    tokens = await _delete_batches(
        session,
        RefreshToken,
        or_(RefreshToken.expires_at < now - EXPIRED_KEEP, RefreshToken.revoked_at < now - REVOKED_KEEP),
    )
    deliveries = await _delete_batches(
        session, ReminderDelivery, ReminderDelivery.occurs_on < vn_today(now) - timedelta(days=DELIVERY_KEEP_DAYS)
    )
    audit = await _delete_batches(session, AuditLog, AuditLog.at < now - AUDIT_KEEP)
    return tokens + deliveries + audit
