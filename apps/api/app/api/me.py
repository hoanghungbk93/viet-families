from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import _issue, _lock_user, revoke_all_refresh
from app.api.deps import current_user
from app.core import security
from app.core.db import get_session
from app.core.errors import AppError
from app.models import User
from app.schemas.auth import TokenPair
from app.schemas.me import DeleteAccountIn, MeOut, MeUpdateIn, PasswordChangeIn
from app.services import households as svc

router = APIRouter(prefix="/me", tags=["me"])


def _wrong_password() -> AppError:
    # 403 chứ không 401: 401 làm app tưởng hết phiên, tự refresh rồi gửi lại.
    return AppError("wrong_password", "Mật khẩu hiện tại không đúng", 403)


@router.get("", response_model=MeOut)
async def get_me(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> MeOut:
    return MeOut.from_user(user, await svc._group_id_of(session, user.id))


@router.patch("", response_model=MeOut)
async def update_me(body: MeUpdateIn, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> MeOut:
    user.display_name = body.display_name
    await session.commit()
    return MeOut.from_user(user, await svc._group_id_of(session, user.id))


@router.post("/password", response_model=TokenPair)
async def change_password(
    body: PasswordChangeIn, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> TokenPair:
    old_hash = user.password_hash
    if not await security.verify_password_async(body.old_password, old_hash):
        raise _wrong_password()
    security.check_password_policy(body.new_password)
    new_hash = await security.hash_password_async(body.new_password)  # bcrypt trước, không giữ khoá lâu
    locked = await _lock_user(session, user.id)
    # Tài khoản bị khoá/xoá, hoặc mật khẩu đổi trong lúc chạy bcrypt: không ghi đè.
    if locked is None or not locked.is_active:
        raise AppError("invalid_token", "Token không hợp lệ", 401)
    if locked.password_hash != old_hash:
        raise _wrong_password()
    locked.password_hash = new_hash
    await revoke_all_refresh(session, locked.id)
    return await _issue(session, locked, None)  # family mới; commit cùng giao dịch với thu hồi


@router.delete("", status_code=204)
async def delete_me(
    body: DeleteAccountIn, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> Response:
    if not await security.verify_password_async(body.password, user.password_hash):
        raise _wrong_password()
    await svc.delete_account(session, user)
    return Response(status_code=204)
