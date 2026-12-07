from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import revoke_all_refresh
from app.api.deps import DbId, require_admin
from app.core.db import get_session
from app.core.errors import AppError
from app.models import AuditLog, DeviceToken, Group, LiveActivityToken, Membership, User
from app.models.base import utcnow
from app.schemas.admin import (
    AdminUserOut,
    AdminUserPage,
    AuditOut,
    AuditPage,
    OverviewOut,
    UserStatusIn,
    decode_cursor,
    encode_cursor,
)
from app.services.admin import lock_admin_set, require_another_active_admin
from app.services.audit import record_audit

router = APIRouter(prefix="/admin", tags=["admin"])

# Nhật ký admin chỉ gồm thao tác quản trị tài khoản; nhật ký hành động trong Nhà (chi tiêu, gia phả...) không lộ ra đây.
_ADMIN_ACTIONS = ("user_deactivated", "user_activated", "account_deleted", "user_promoted_admin")
_DATA_WHITELIST = ("reason", "user_id", "via")

_HOUSEHOLDS = select(func.count(Membership.id)).where(Membership.user_id == User.id).correlate(User).scalar_subquery()


def _out(user: User, household_count: int) -> AdminUserOut:
    return AdminUserOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        role=user.role,
        is_active=user.is_active,
        created_at=user.created_at,
        household_count=household_count,
    )


def _like(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


@router.get("/users", response_model=AdminUserPage)
async def list_users(
    q: str | None = Query(None, max_length=100),
    status: Literal["active", "inactive"] | None = None,
    cursor: str | None = Query(None, max_length=64),
    limit: int = Query(50, ge=1, le=100),
    _: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    stmt = select(User, _HOUSEHOLDS).order_by(User.id).limit(limit + 1)
    if q and q.strip():
        pat = _like(q.strip())
        stmt = stmt.where(User.email.ilike(pat, escape="\\") | User.display_name.ilike(pat, escape="\\"))
    if status is not None:
        stmt = stmt.where(User.is_active.is_(status == "active"))
    if cursor is not None:
        stmt = stmt.where(User.id > decode_cursor(cursor))
    rows = (await session.execute(stmt)).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return AdminUserPage(items=[_out(u, n) for u, n in rows], next_cursor=encode_cursor(rows[-1][0].id) if more else None)


@router.patch("/users/{user_id}", response_model=AdminUserOut)
async def set_user_status(
    user_id: DbId,
    body: UserStatusIn,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    if user_id == admin.id:
        raise AppError("cannot_modify_self", "Không thể tự khoá hoặc mở tài khoản của chính mình", 409)
    # Khoá theo id tăng dần: đích + người thao tác + mọi admin hoạt động (xem services/admin.py).
    rows, active_admins = await lock_admin_set(session, user_id, admin.id)
    actor = rows.get(admin.id)
    if actor is None or not actor.is_active or actor.role != "admin":  # bị khoá/hạ quyền trong lúc chờ khoá
        raise AppError("invalid_token", "Token không hợp lệ", 401)
    target = rows.get(user_id)
    if target is None:
        raise AppError("not_found", "Không tìm thấy người dùng", 404)
    if target.is_active != body.is_active:
        if not body.is_active:
            # Phòng thủ: hiện không tới được (người gọi là admin hoạt động khác đích nên luôn còn >= 2),
            # giữ lại để luật "luôn còn một admin" không phụ thuộc vào kiểm tra tự khoá ở trên.
            require_another_active_admin(target, active_admins)
            await revoke_all_refresh(session, target.id)
            # Không đẩy thông báo nào tới thiết bị của tài khoản bị khoá.
            await session.execute(delete(DeviceToken).where(DeviceToken.user_id == target.id))
            await session.execute(delete(LiveActivityToken).where(LiveActivityToken.user_id == target.id))
        target.is_active = body.is_active
        record_audit(
            session,
            admin.id,
            "user_activated" if body.is_active else "user_deactivated",
            "user",
            target.id,
            {"reason": body.reason},
        )
    await session.commit()
    count = (await session.execute(select(func.count(Membership.id)).where(Membership.user_id == target.id))).scalar_one()
    return _out(target, count)


@router.get("/audit", response_model=AuditPage)
async def list_audit(
    cursor: str | None = Query(None, max_length=64),
    limit: int = Query(50, ge=1, le=100),
    _: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    stmt = (
        select(AuditLog)
        .where(AuditLog.target_type == "user", AuditLog.action.in_(_ADMIN_ACTIONS))
        .order_by(AuditLog.id.desc())
        .limit(limit + 1)
    )
    if cursor is not None:
        stmt = stmt.where(AuditLog.id < decode_cursor(cursor))
    rows = list((await session.execute(stmt)).scalars())
    more = len(rows) > limit
    rows = rows[:limit]
    items = [
        AuditOut(
            id=r.id,
            actor_id=r.actor_id,
            action=r.action,
            target_type=r.target_type,
            target_id=r.target_id,
            data={k: v for k, v in r.data.items() if k in _DATA_WHITELIST},
            at=r.at,
        )
        for r in rows
    ]
    return AuditPage(items=items, next_cursor=encode_cursor(rows[-1].id) if more else None)


@router.get("/overview", response_model=OverviewOut)
async def overview(_: User = Depends(require_admin), session: AsyncSession = Depends(get_session)):
    since = utcnow() - timedelta(days=7)
    users, active, new = (
        await session.execute(
            select(
                func.count(User.id),
                func.count(User.id).filter(User.is_active.is_(True)),
                func.count(User.id).filter(User.created_at >= since),
            )
        )
    ).one()
    households = (await session.execute(select(func.count(Group.id)))).scalar_one()
    return OverviewOut(users=users, active_users=active, households=households, new_users_7d=new)
