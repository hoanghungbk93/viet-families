from typing import Annotated

from fastapi import Depends, Path, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.db import get_session
from app.core.errors import AppError
from app.models import Membership, Role, User


DbId = Annotated[int, Path(ge=1, le=2**63 - 1)]
_MAX_VERSION = 2**31 - 1


async def current_user(request: Request, session: AsyncSession = Depends(get_session)) -> User:
    """Đọc lại user từ DB mỗi request: bị khoá (is_active=false) là token đang có thôi hiệu lực ngay."""
    auth = request.headers.get("authorization", "")
    scheme, _, token = auth.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise AppError("not_authenticated", "Bạn chưa đăng nhập", 401)
    claims = security.decode_access_token(token.strip())
    try:
        user_id = int(claims["sub"])
    except (TypeError, ValueError):
        raise AppError("invalid_token", "Token không hợp lệ", 401) from None
    user = await session.get(User, user_id)
    if user is None or not user.is_active:
        raise AppError("invalid_token", "Token không hợp lệ", 401)
    return user


async def require_admin(user: User = Depends(current_user)) -> User:
    if user.role != Role.admin:
        raise AppError("admin_only", "Chỉ quản trị viên được làm việc này", 403)
    return user


async def current_membership(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> Membership:
    m = (await session.execute(select(Membership).where(Membership.user_id == user.id))).scalar_one_or_none()
    if m is None:
        raise AppError("no_household", "Bạn chưa ở trong Nhà nào", 404)
    return m


async def require_owner(m: Membership = Depends(current_membership)) -> Membership:
    if m.role != "owner":
        raise AppError("owner_only", "Chỉ chủ nhà được làm việc này", 403)
    return m


def if_match(request: Request) -> int:
    """Phiên bản client đang giữ (khoá lạc quan). Thiếu -> 428, không phải số nguyên hợp lệ -> 400."""
    raw = request.headers.get("if-match")
    if raw is None:
        raise AppError("if_match_required", "Thiếu header If-Match", 428)
    raw = raw.strip().strip('"')
    if not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= _MAX_VERSION:
        raise AppError("invalid_if_match", "If-Match phải là số phiên bản", 400)
    return int(raw)
