from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.db import get_session
from app.core.errors import AppError
from app.models import Role, User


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
