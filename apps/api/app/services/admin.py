from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models import Role, User


async def lock_admin_set(
    session: AsyncSession, *user_ids: int, deleting: int | None = None
) -> tuple[dict[int, User], int]:
    """Khoá (FOR NO KEY UPDATE, id tăng dần, đọc lại sau khoá) các user đã cho CÙNG MỌI admin đang hoạt động.
    Trả (các dòng đã khoá theo id, số admin hoạt động); id không còn thì vắng mặt trong dict.
    Mọi đường có thể làm số admin hoạt động giảm đều phải đi qua đây để hai admin không tự khoá nhau
    song song (chỉ khoá dòng đích thì cả hai cùng thấy "còn admin kia").

    NO KEY UPDATE: hai bên gọi hàm này vẫn loại trừ nhau, nhưng kiểm khoá ngoại (KEY SHARE) của request khác
    tới các dòng user này (vd sửa khoản chi có người chi là admin) không bị chặn, nên không deadlock với
    phần CASCADE/SET NULL khi xoá user. `deleting`: dòng sắp bị DELETE, được nâng lên FOR UPDATE ngay sau
    (DELETE cần khoá đó; nâng trước mọi khoá group/membership nên người đang giữ KEY SHARE commit được)."""
    ids = set(user_ids) | ({deleting} if deleting is not None else set())
    stmt = (
        select(User)
        .where(or_(User.id.in_(ids), and_(User.role == Role.admin.value, User.is_active.is_(True))))
        .order_by(User.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    rows = {u.id: u for u in (await session.execute(stmt)).scalars()}
    if deleting is not None and deleting in rows:
        await session.execute(select(User.id).where(User.id == deleting).with_for_update())
    active_admins = sum(1 for u in rows.values() if u.role == Role.admin.value and u.is_active)
    return rows, active_admins


def require_another_active_admin(target: User, active_admins: int) -> None:
    """409 last_admin nếu `target` là admin hoạt động cuối cùng (mất nó thì không còn admin nào)."""
    if target.role == Role.admin.value and target.is_active and active_admins <= 1:
        raise AppError("last_admin", "Đây là quản trị viên hoạt động cuối cùng", 409)
