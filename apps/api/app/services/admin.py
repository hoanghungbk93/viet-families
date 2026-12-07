from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models import Role, User


async def lock_admin_set(session: AsyncSession, *user_ids: int) -> tuple[dict[int, User], int]:
    """Khoá (FOR UPDATE, id tăng dần, đọc lại sau khoá) các user đã cho CÙNG MỌI admin đang hoạt động.
    Trả (các dòng đã khoá theo id, số admin hoạt động); id không còn thì vắng mặt trong dict.
    Mọi đường có thể làm số admin hoạt động giảm đều phải đi qua đây để hai admin không tự khoá nhau
    song song (chỉ khoá dòng đích thì cả hai cùng thấy "còn admin kia")."""
    stmt = (
        select(User)
        .where(or_(User.id.in_(set(user_ids)), and_(User.role == Role.admin.value, User.is_active.is_(True))))
        .order_by(User.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    rows = {u.id: u for u in (await session.execute(stmt)).scalars()}
    active_admins = sum(1 for u in rows.values() if u.role == Role.admin.value and u.is_active)
    return rows, active_admins


def require_another_active_admin(target: User, active_admins: int) -> None:
    """409 last_admin nếu `target` là admin hoạt động cuối cùng (mất nó thì không còn admin nào)."""
    if target.role == Role.admin.value and target.is_active and active_admins <= 1:
        raise AppError("last_admin", "Đây là quản trị viên hoạt động cuối cùng", 409)
