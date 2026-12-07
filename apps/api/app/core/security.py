import hashlib
import secrets
from datetime import timedelta
from pathlib import Path

import bcrypt
import jwt
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.errors import AppError
from app.models.base import utcnow

BCRYPT_ROUNDS = 12
MIN_PASSWORD_LEN = 8
MAX_PASSWORD_BYTES = 72  # giới hạn của bcrypt
JWT_ALG = "HS256"

COMMON_PASSWORDS: frozenset[str] = frozenset(
    line.strip().lower()
    for line in (Path(__file__).parent / "common_passwords.txt").read_text(encoding="utf-8").splitlines()
    if line.strip()
)


def normalize_email(s: str) -> str:
    return s.strip().lower()


def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds=BCRYPT_ROUNDS)).decode()


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode(), hashed.encode())
    except ValueError:
        return False


async def hash_password_async(pw: str) -> str:
    return await run_in_threadpool(hash_password, pw)


async def verify_password_async(pw: str, hashed: str) -> bool:
    return await run_in_threadpool(verify_password, pw, hashed)


# Hash giả để đường "email không tồn tại" tốn thời gian như đường đúng email.
DUMMY_HASH: str = hash_password(secrets.token_urlsafe(16))


def check_password_policy(pw: str) -> None:
    if len(pw) < MIN_PASSWORD_LEN:
        raise AppError("weak_password", f"Mật khẩu cần ít nhất {MIN_PASSWORD_LEN} ký tự", 422)
    if len(pw.encode()) > MAX_PASSWORD_BYTES:
        raise AppError("weak_password", f"Mật khẩu dài tối đa {MAX_PASSWORD_BYTES} byte", 422)
    if pw.lower() in COMMON_PASSWORDS:
        raise AppError("weak_password", "Mật khẩu quá phổ biến, hãy chọn mật khẩu khác", 422)


def create_access_token(user_id: int, role: str, ttl: timedelta | None = None) -> str:
    now = utcnow()
    ttl = ttl if ttl is not None else timedelta(minutes=settings.access_token_minutes)
    payload = {"sub": str(user_id), "role": role, "iat": now, "exp": now + ttl}
    return jwt.encode(payload, settings.jwt_secret, algorithm=JWT_ALG)


def decode_access_token(token: str) -> dict:
    try:
        return jwt.decode(
            token, settings.jwt_secret, algorithms=[JWT_ALG], options={"require": ["exp", "sub"]}
        )
    except jwt.ExpiredSignatureError:
        raise AppError("token_expired", "Phiên đăng nhập đã hết hạn", 401) from None
    except jwt.PyJWTError:
        raise AppError("invalid_token", "Token không hợp lệ", 401) from None


def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()
