import asyncio
import logging
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import login_guard, otp, security
from app.core.config import settings
from app.core.db import get_session
from app.core.errors import AppError
from app.core.ratelimit import client_ip
from app.models import RefreshToken, User
from app.models.base import utcnow
from app.schemas.auth import (
    EmailIn,
    LoginIn,
    PasswordResetIn,
    RefreshIn,
    RegisterIn,
    TokenPair,
    UserOut,
    VerifyEmailIn,
)

log = logging.getLogger("app.auth")
router = APIRouter(prefix="/auth", tags=["auth"])

# Dùng lại token vừa xoay trong khoảng này coi là hai request đua nhau (app gửi trùng), không phải bị đánh cắp.
REFRESH_REUSE_GRACE_SECONDS = 10


def _invalid_credentials() -> AppError:
    return AppError("invalid_credentials", "Email hoặc mật khẩu không đúng", 401)


def _invalid_refresh() -> AppError:
    return AppError("invalid_refresh_token", "Phiên đăng nhập không hợp lệ hoặc đã hết hạn", 401)


# Thứ tự khoá duy nhất cho mọi thao tác trên refresh token: dòng `users` trước, rồi mới tới dòng
# `refresh_tokens`. Login (lúc cấp token), refresh, logout, đặt lại mật khẩu, thu hồi khi dùng lại, admin
# khoá tài khoản và xoá tài khoản (qua services/admin.py lock_admin_set) đều đi qua khoá user, nên một
# UPDATE thu hồi luôn bắt đầu sau khi request song song đã commit token mới, không sót token đó (READ
# COMMITTED chỉ thấy snapshot lúc câu lệnh bắt đầu).
# Khoá user là FOR NO KEY UPDATE: vẫn loại trừ nhau, nhưng không chặn kiểm khoá ngoại (KEY SHARE) của
# request khác; chỉ dòng sắp bị DELETE mới khoá FOR UPDATE (xem lock_admin_set).


async def _user_by_email(session: AsyncSession, email: str, lock: bool = False) -> User | None:
    stmt = select(User).where(func.lower(User.email) == email)
    if lock:
        stmt = stmt.with_for_update(key_share=True)
    return (await session.execute(stmt)).scalar_one_or_none()


async def _lock_user(session: AsyncSession, user_id: int) -> User | None:
    stmt = select(User).where(User.id == user_id).with_for_update(key_share=True).execution_options(populate_existing=True)
    return (await session.execute(stmt)).scalar_one_or_none()


async def _issue(
    session: AsyncSession, user: User, family_id: uuid.UUID | None, replaces: RefreshToken | None = None
) -> TokenPair:
    """Cấp cặp token. family_id=None (login) thì mở family mới; refresh thì giữ family cũ và
    đánh dấu token cũ đã bị thay (`replaces`). Commit."""
    raw = security.new_refresh_token()
    token = RefreshToken(
        user_id=user.id,
        token_hash=security.hash_token(raw),
        family_id=family_id or uuid.uuid4(),
        expires_at=utcnow() + timedelta(days=settings.refresh_token_days),
    )
    session.add(token)
    await session.flush()
    if replaces is not None:
        replaces.revoked_at = utcnow()
        replaces.replaced_by_id = token.id
    await session.commit()
    return TokenPair(access_token=security.create_access_token(user.id, user.role), refresh_token=raw)


async def revoke_all_refresh(session: AsyncSession, user_id: int) -> None:
    """Thu hồi mọi refresh token còn sống của user. Không commit.
    Caller PHẢI giữ khoá trên dòng user trước (xem thứ tự khoá ở đầu file)."""
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )


async def _revoke_family(session: AsyncSession, family_id: uuid.UUID) -> None:
    """Không commit. Caller PHẢI giữ khoá trên dòng user của family."""
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )


@router.post("/register", response_model=UserOut, status_code=201)
async def register(body: RegisterIn, session: AsyncSession = Depends(get_session)) -> UserOut:
    security.check_password_policy(body.password)
    user = User(
        email=body.email,
        password_hash=await security.hash_password_async(body.password),
        display_name=body.display_name,
    )
    session.add(user)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise AppError("email_taken", "Email này đã được đăng ký", 409) from None
    try:
        await otp.request_code(user.email, "verify_email", deliver=True)
    except AppError as exc:
        # Tài khoản đã tạo xong; không trả lỗi (thử lại sẽ thành 409). Người dùng lấy mã qua /email/resend.
        log.warning("register: không gửi được mã xác minh cho user %s: %s", user.id, exc.code)
    return UserOut.from_user(user)


@router.post("/email/verify", status_code=204)
async def verify_email(body: VerifyEmailIn, request: Request, session: AsyncSession = Depends(get_session)) -> Response:
    await otp.verify_code(body.email, "verify_email", body.code, client_ip(request))
    await session.execute(
        update(User)
        .where(func.lower(User.email) == body.email, User.email_verified_at.is_(None))
        .values(email_verified_at=utcnow())
    )
    await session.commit()
    return Response(status_code=204)


@router.post("/email/resend", status_code=204)
async def resend_verify_email(body: EmailIn, session: AsyncSession = Depends(get_session)) -> Response:
    """Trả giống nhau dù email có tài khoản hay không."""
    user = await _user_by_email(session, body.email)
    deliver = user is not None and user.is_active and user.email_verified_at is None
    await otp.request_code(body.email, "verify_email", deliver=deliver)
    return Response(status_code=204)


@router.post("/login", response_model=TokenPair)
async def login(body: LoginIn, request: Request, session: AsyncSession = Depends(get_session)) -> TokenPair:
    ip = client_ip(request)
    await login_guard.check(body.email, ip)
    delay = login_guard.delay_seconds(await login_guard.email_failures(body.email))
    if delay > 0:
        await asyncio.sleep(delay)

    user = await _user_by_email(session, body.email)
    # Email lạ vẫn chạy bcrypt (hash giả) để thời gian trả lời không lộ email nào đã đăng ký.
    hashed = user.password_hash if user is not None else security.DUMMY_HASH
    password_ok = await security.verify_password_async(body.password, hashed)
    if user is not None and user.is_active and password_ok:
        # Khoá user rồi kiểm lại: nếu đặt lại mật khẩu (hoặc admin khoá) commit trong lúc chạy bcrypt,
        # không được cấp token bằng mật khẩu cũ.
        user = await _lock_user(session, user.id)
        password_ok = user is not None and user.password_hash == hashed
    if user is None or not user.is_active or not password_ok:
        await login_guard.record_failure(body.email, ip)
        raise _invalid_credentials()

    await login_guard.record_success(body.email, ip)
    return await _issue(session, user, None)


@router.post("/refresh", response_model=TokenPair)
async def refresh(body: RefreshIn, session: AsyncSession = Depends(get_session)) -> TokenPair:
    token_hash = security.hash_token(body.refresh_token)
    user_id = (
        await session.execute(select(RefreshToken.user_id).where(RefreshToken.token_hash == token_hash))
    ).scalar_one_or_none()
    if user_id is None:
        raise _invalid_refresh()
    # Khoá user rồi khoá token (thứ tự chung): hai refresh cùng token, hoặc refresh chạy đua với
    # logout/đặt lại mật khẩu/thu hồi, đi lần lượt. Đọc lại token sau khi có khoá.
    user = await _lock_user(session, user_id)
    row = (
        await session.execute(
            select(RefreshToken)
            .where(RefreshToken.token_hash == token_hash)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if user is None or row is None:
        raise _invalid_refresh()

    if row.revoked_at is not None:
        if row.replaced_by_id is None:  # đã logout / đặt lại mật khẩu / bị thu hồi
            raise _invalid_refresh()
        if utcnow() - row.revoked_at > timedelta(seconds=REFRESH_REUSE_GRACE_SECONDS):
            # Token đã xoay bị dùng lại: coi như bị đánh cắp, thu hồi cả lần đăng nhập đó.
            await _revoke_family(session, row.family_id)
            await session.commit()
            log.warning("refresh token reused: user=%s family=%s", row.user_id, row.family_id)
            raise AppError("refresh_reused", "Phiên đăng nhập đã bị thu hồi, vui lòng đăng nhập lại", 401)
        raise AppError("refresh_superseded", "Phiên đăng nhập vừa được gia hạn ở request khác", 401)

    if row.expires_at <= utcnow() or not user.is_active:
        raise _invalid_refresh()
    return await _issue(session, user, row.family_id, replaces=row)


@router.post("/logout", status_code=204)
async def logout(body: RefreshIn, session: AsyncSession = Depends(get_session)) -> Response:
    row = (
        await session.execute(
            select(RefreshToken.user_id, RefreshToken.family_id).where(
                RefreshToken.token_hash == security.hash_token(body.refresh_token)
            )
        )
    ).one_or_none()
    if row is not None:
        await _lock_user(session, row.user_id)
        await _revoke_family(session, row.family_id)
        await session.commit()
    return Response(status_code=204)


@router.post("/password/forgot", status_code=204)
async def forgot_password(body: EmailIn, session: AsyncSession = Depends(get_session)) -> Response:
    """Trả giống nhau dù email có tài khoản hay không."""
    user = await _user_by_email(session, body.email)
    await otp.request_code(body.email, "reset_password", deliver=user is not None and user.is_active)
    return Response(status_code=204)


@router.post("/password/reset", status_code=204)
async def reset_password(body: PasswordResetIn, request: Request, session: AsyncSession = Depends(get_session)) -> Response:
    security.check_password_policy(body.new_password)  # trước khi tiêu mã, để mật khẩu yếu không làm mất mã
    await otp.verify_code(body.email, "reset_password", body.code, client_ip(request))
    new_hash = await security.hash_password_async(body.new_password)  # bcrypt trước, không giữ khoá lâu
    user = await _user_by_email(session, body.email, lock=True)
    if user is None or not user.is_active:
        raise AppError("otp_invalid", "Mã không đúng hoặc đã hết hạn", 400)
    user.password_hash = new_hash
    await revoke_all_refresh(session, user.id)
    await session.commit()
    return Response(status_code=204)
