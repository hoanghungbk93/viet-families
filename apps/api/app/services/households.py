"""Nhà, thành viên, mã mời.

Thứ tự khoá duy nhất (khớp auth): dòng `users` (id tăng dần) -> dòng `groups` -> mọi dòng `memberships`
của Nhà (id tăng dần) -> dòng `invites`. Mọi thao tác đổi thành viên hay chủ nhà đi qua `_scope`, nên hai
request song song luôn xếp hàng ở khoá user/group, đếm chủ nhà chỉ xảy ra khi đang giữ hết khoá.
"""

import hashlib
import hmac
import re
import secrets
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import AppError
from app.models import ExpenseCategory, Group, Invite, Membership, User
from app.models.base import utcnow
from app.services.admin import lock_admin_set, require_another_active_admin
from app.services.audit import record_audit

CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8
INVITE_TTL = timedelta(days=7)
DEFAULT_CATEGORIES = [
    ("Ăn uống", "restaurant"),
    ("Đi chợ", "cart"),
    ("Học hành", "school"),
    ("Điện nước", "flash"),
    ("Đi lại", "car"),
    ("Y tế", "medkit"),
    ("Hiếu hỉ", "gift"),
    ("Giỗ chạp", "flower"),
    ("Mua sắm", "bag"),
    ("Khác", "ellipsis-horizontal"),
]


def new_invite_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def hash_invite_code(code: str) -> str:
    normalized = re.sub(r"\s+", "", code).upper()
    return hmac.new(settings.otp_secret.encode(), b"invite:" + normalized.encode(), hashlib.sha256).hexdigest()


def _invalid_invite() -> AppError:
    return AppError("invite_invalid", "Mã mời không đúng hoặc đã hết hạn", 400)


def _no_household() -> AppError:
    return AppError("no_household", "Bạn chưa ở trong Nhà nào", 404)


async def _lock_users(session: AsyncSession, user_ids: list[int]) -> None:
    ordered = sorted(set(user_ids))
    if ordered:
        # populate_existing: đọc lại trạng thái mới nhất sau khi giữ khoá
        await session.execute(
            select(User)
            .where(User.id.in_(ordered))
            .order_by(User.id)
            .with_for_update(key_share=True)  # NO KEY UPDATE: không chặn kiểm khoá ngoại tới user (xem lock_admin_set)
            .execution_options(populate_existing=True)
        )


async def _members(session: AsyncSession, group_id: int) -> list[Membership]:
    stmt = (
        select(Membership)
        .where(Membership.group_id == group_id)
        .order_by(Membership.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return list((await session.execute(stmt)).scalars())


async def _group_id_of(session: AsyncSession, user_id: int) -> int | None:
    return (await session.execute(select(Membership.group_id).where(Membership.user_id == user_id))).scalar_one_or_none()


async def _scope(
    session: AsyncSession, actor_id: int, other_user_ids: tuple[int, ...] = ()
) -> tuple[Group, list[Membership], Membership]:
    """Khoá user(s) -> group -> mọi membership của Nhà người gọi; trả về (group, members, membership của người gọi)."""
    group_id = await _group_id_of(session, actor_id)
    if group_id is None:
        raise _no_household()
    await _lock_users(session, [actor_id, *other_user_ids])
    group = (
        await session.execute(select(Group).where(Group.id == group_id).with_for_update().execution_options(populate_existing=True))
    ).scalar_one_or_none()
    if group is None:
        raise _no_household()
    members = await _members(session, group_id)
    mine = next((m for m in members if m.user_id == actor_id), None)
    if mine is None:  # đã bị xoá khỏi Nhà trong lúc chờ khoá
        raise _no_household()
    return group, members, mine


def _require_owner(mine: Membership) -> None:
    if mine.role != "owner":
        raise AppError("owner_only", "Chỉ chủ nhà được làm việc này", 403)


def _require_verified(user: User, action: str) -> None:
    if user.email_verified_at is None:
        raise AppError("email_not_verified", f"Hãy xác minh email trước khi {action}", 403)


async def create_household(session: AsyncSession, user: User, name: str) -> Group:
    await _lock_users(session, [user.id])
    await session.refresh(user)
    _require_verified(user, "tạo Nhà")
    if await _group_id_of(session, user.id) is not None:
        raise AppError("already_in_household", "Bạn đã ở trong một Nhà", 409)
    group = Group(kind="household", name=name, created_by=user.id)
    session.add(group)
    await session.flush()
    session.add(Membership(group_id=group.id, user_id=user.id, role="owner"))
    for i, (cat, icon) in enumerate(DEFAULT_CATEGORIES):
        session.add(ExpenseCategory(group_id=group.id, name=cat, icon=icon, sort=i))
    record_audit(session, user.id, "household.create", "group", group.id, {})
    await session.commit()
    return group


async def rename(session: AsyncSession, user: User, name: str) -> Group:
    group, _, mine = await _scope(session, user.id)
    _require_owner(mine)
    group.name = name
    await session.commit()
    return group


async def create_invite(session: AsyncSession, user: User, max_uses: int) -> tuple[Invite, str]:
    group, _, mine = await _scope(session, user.id)
    _require_owner(mine)
    code = new_invite_code()
    invite = Invite(
        group_id=group.id,
        code_hash=hash_invite_code(code),
        expires_at=utcnow() + INVITE_TTL,
        max_uses=max_uses,
        used_count=0,
        created_by=user.id,
    )
    session.add(invite)
    await session.commit()
    return invite, code


async def list_invites(session: AsyncSession, group_id: int) -> list[Invite]:
    stmt = select(Invite).where(Invite.group_id == group_id).order_by(Invite.id.desc())
    return list((await session.execute(stmt)).scalars())


async def revoke_invite(session: AsyncSession, user: User, invite_id: int) -> None:
    group, _, mine = await _scope(session, user.id)
    _require_owner(mine)
    invite = (
        await session.execute(
            select(Invite).where(Invite.id == invite_id, Invite.group_id == group.id).with_for_update()
        )
    ).scalar_one_or_none()
    if invite is None:
        raise AppError("invite_not_found", "Không tìm thấy mã mời", 404)
    if invite.revoked_at is None:
        invite.revoked_at = utcnow()
    await session.commit()


async def _load_invite_locked(session: AsyncSession, invite_id: int) -> Invite | None:
    stmt = select(Invite).where(Invite.id == invite_id).with_for_update().execution_options(populate_existing=True)
    return (await session.execute(stmt)).scalar_one_or_none()


async def join_by_code(session: AsyncSession, user: User, code: str) -> Membership:
    await _lock_users(session, [user.id])
    _require_verified(user, "vào Nhà")  # _lock_users đã đọc lại dòng user (populate_existing)
    if await _group_id_of(session, user.id) is not None:
        raise AppError("already_in_household", "Bạn đã ở trong một Nhà", 409)
    code_hash = hash_invite_code(code)
    found = (
        await session.execute(select(Invite.id, Invite.group_id).where(Invite.code_hash == code_hash))
    ).one_or_none()
    if found is None:
        raise _invalid_invite()
    invite_id, group_id = found
    # group trước invite: Nhà đang bị xoá/rời cuối cùng thì join xếp hàng sau, không chèn thành viên vào Nhà sắp biến mất
    group = (await session.execute(select(Group).where(Group.id == group_id).with_for_update())).scalar_one_or_none()
    if group is None:
        raise _invalid_invite()
    invite = await _load_invite_locked(session, invite_id)
    if (
        invite is None
        or invite.revoked_at is not None
        or invite.expires_at <= utcnow()
        or invite.used_count >= invite.max_uses
    ):
        raise _invalid_invite()
    invite.used_count = invite.used_count + 1
    m = Membership(group_id=group_id, user_id=user.id, role="member")
    session.add(m)
    await session.commit()
    return m


async def leave(session: AsyncSession, user: User, confirm_delete: bool) -> None:
    group, members, mine = await _scope(session, user.id)
    others = [m for m in members if m.user_id != user.id]
    if not others:
        if not confirm_delete:
            raise AppError("last_member", "Bạn là người cuối cùng, rời đi sẽ xoá toàn bộ dữ liệu của Nhà", 409)
        record_audit(session, user.id, "household.delete", "group", group.id, {"reason": "last_member_left"})
        await session.execute(delete(Group).where(Group.id == group.id))
    else:
        if mine.role == "owner" and not any(m.role == "owner" for m in others):
            raise AppError("must_transfer_owner", "Hãy chuyển quyền chủ nhà cho người khác trước khi rời", 409)
        await session.execute(delete(Membership).where(Membership.id == mine.id))
    await session.commit()


async def delete_household(session: AsyncSession, user: User) -> None:
    group, _, mine = await _scope(session, user.id)
    _require_owner(mine)
    record_audit(session, user.id, "household.delete", "group", group.id, {"reason": "owner_deleted"})
    await session.execute(delete(Group).where(Group.id == group.id))
    await session.commit()


async def transfer_owner(session: AsyncSession, owner_m: Membership, target_user_id: int) -> None:
    """Chủ cũ trở thành thành viên thường; người nhận thành chủ."""
    group, members, mine = await _scope(session, owner_m.user_id, (target_user_id,))
    _require_owner(mine)
    target = next((m for m in members if m.user_id == target_user_id), None)
    if target is None:
        raise AppError("member_not_found", "Không tìm thấy thành viên này trong Nhà", 404)
    if target.user_id == mine.user_id:
        raise AppError("invalid_target", "Bạn đã là chủ nhà", 400)
    target.role = "owner"
    mine.role = "member"
    record_audit(session, mine.user_id, "household.transfer_owner", "group", group.id, {"to_user_id": target_user_id})
    await session.commit()


async def remove_member(session: AsyncSession, owner_m: Membership, user_id: int) -> None:
    group, members, mine = await _scope(session, owner_m.user_id, (user_id,))
    _require_owner(mine)
    if user_id == mine.user_id:
        raise AppError("invalid_target", "Muốn rời Nhà hãy dùng chức năng Rời Nhà", 400)
    target = next((m for m in members if m.user_id == user_id), None)
    if target is None:
        raise AppError("member_not_found", "Không tìm thấy thành viên này trong Nhà", 404)
    await session.execute(delete(Membership).where(Membership.id == target.id))
    record_audit(session, mine.user_id, "household.remove_member", "group", group.id, {"user_id": user_id})
    await session.commit()


async def delete_account(session: AsyncSession, user: User) -> None:
    """Xoá tài khoản theo spec 6.5. Khoá user trước (cũng chặn token song song), rồi đi đúng đường khoá
    của `_scope`. Kiểm quy tắc chủ nhà TRƯỚC khi xoá user (xoá user kéo theo xoá membership)."""
    from app.api.auth import revoke_all_refresh  # tránh import vòng ở đầu file

    # Luôn khoá cùng mọi admin hoạt động (một thứ tự khoá duy nhất) và xét vai trò THEO DÒNG ĐÃ KHOÁ,
    # không theo `user.role` có thể đã cũ: admin mới được nâng/hạ quyền song song vẫn được xử lý đúng.
    rows, active_admins = await lock_admin_set(session, deleting=user.id)
    locked = rows.get(user.id)
    if locked is None:  # bấm xoá hai lần: request kia đã xoá xong
        raise AppError("invalid_token", "Token không hợp lệ", 401)
    require_another_active_admin(locked, active_admins)
    try:
        group, members, mine = await _scope(session, user.id)
    except AppError as exc:
        # Giữ khoá user thì membership chỉ có thể biến mất (chủ nhà xoá Nhà song song), không thể xuất hiện.
        if exc.code != "no_household":
            raise
        group = None
    if group is not None:
        others = [m for m in members if m.user_id != user.id]
        if not others:
            record_audit(session, None, "household.delete", "group", group.id, {"reason": "last_member_deleted_account"})
            await session.execute(delete(Group).where(Group.id == group.id))
        elif mine.role == "owner" and not any(m.role == "owner" for m in others):
            raise AppError("must_transfer_owner", "Hãy chuyển quyền chủ nhà cho người khác trước khi xoá tài khoản", 409)
    await revoke_all_refresh(session, user.id)
    record_audit(session, None, "account_deleted", "user", None, {"user_id": user.id})
    await session.execute(delete(User).where(User.id == user.id))
    await session.commit()
