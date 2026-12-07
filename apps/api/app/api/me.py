from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import _invalid_credentials, _issue, _lock_user, revoke_all_refresh
from app.api.deps import current_user
from app.core import security
from app.core.db import get_session
from app.models import User
from app.schemas.auth import TokenPair
from app.schemas.me import DeleteAccountIn, MeOut, MeUpdateIn, PasswordChangeIn
from app.services import households as svc

router = APIRouter(prefix="/me", tags=["me"])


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
        raise _invalid_credentials()
    security.check_password_policy(body.new_password)
    new_hash = await security.hash_password_async(body.new_password)  # bcrypt trước, không giữ khoá lâu
    locked = await _lock_user(session, user.id)
    # Mật khẩu (hoặc tài khoản) đổi trong lúc chạy bcrypt: không ghi đè.
    if locked is None or not locked.is_active or locked.password_hash != old_hash:
        raise _invalid_credentials()
    locked.password_hash = new_hash
    await revoke_all_refresh(session, locked.id)
    return await _issue(session, locked, None)  # family mới; commit cùng giao dịch với thu hồi


@router.delete("", status_code=204)
async def delete_me(
    body: DeleteAccountIn, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> Response:
    if not await security.verify_password_async(body.password, user.password_hash):
        raise _invalid_credentials()
    await svc.delete_account(session, user)
    return Response(status_code=204)
