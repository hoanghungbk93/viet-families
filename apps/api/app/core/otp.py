"""Mã một lần gửi qua email (Redis, HMAC bằng settings.otp_secret)."""

import hashlib
import hmac
import secrets
from typing import Literal

from app.core.config import settings
from app.core.db import SessionLocal
from app.core.errors import AppError
from app.core.redis import redis_or_503
from app.services import email_templates
from app.services.email import enqueue_email

Purpose = Literal["verify_email", "reset_password"]

TTL_SECONDS = 600
MAX_ATTEMPTS = 5
MAX_SENDS = 3
SENDS_WINDOW_SECONDS = 900
GLOBAL_FAIL_KEY = "otp:fail:global"
GLOBAL_FAIL_LIMIT = 100
GLOBAL_FAIL_WINDOW_SECONDS = 3600

_TEMPLATES = {"verify_email": email_templates.verify_email, "reset_password": email_templates.reset_password}


def _invalid() -> AppError:
    return AppError("otp_invalid", "Mã không đúng hoặc đã hết hạn", 400)


def _code_key(email: str, purpose: str) -> str:
    return f"otp:{purpose}:{email}"


def _hash(email: str, purpose: str, code: str) -> str:
    msg = f"{purpose}:{email}:{code}".encode()
    return hmac.new(settings.otp_secret.encode(), msg, hashlib.sha256).hexdigest()


async def _deliver(email: str, purpose: Purpose, code: str) -> None:
    subject, body = _TEMPLATES[purpose](code)
    async with SessionLocal() as session:
        enqueue_email(session, email, subject, body)
        await session.commit()


async def request_code(email: str, purpose: Purpose, deliver: bool) -> None:
    """Đếm lượt gửi như nhau dù email có tài khoản hay không (deliver=False), để không lộ email."""
    sends_key = f"otp:sends:{email}"
    async with redis_or_503() as r:
        async with r.pipeline(transaction=True) as pipe:
            sends, _, ttl = await (
                pipe.incr(sends_key).expire(sends_key, SENDS_WINDOW_SECONDS, nx=True).ttl(sends_key).execute()
            )
        if sends > MAX_SENDS:
            raise AppError(
                "rate_limited",
                "Bạn đã yêu cầu mã quá nhiều lần, vui lòng thử lại sau 15 phút",
                429,
                headers={"Retry-After": str(max(int(ttl), 1))},
            )
        if not deliver:
            return
        code = f"{secrets.randbelow(1_000_000):06d}"
        key = _code_key(email, purpose)
        async with r.pipeline(transaction=True) as pipe:
            await pipe.delete(key).hset(key, mapping={"hash": _hash(email, purpose, code), "attempts": 0}).expire(
                key, TTL_SECONDS
            ).execute()
    await _deliver(email, purpose, code)


async def verify_code(email: str, purpose: Purpose, code: str) -> None:
    key = _code_key(email, purpose)
    async with redis_or_503() as r:
        if int(await r.get(GLOBAL_FAIL_KEY) or 0) >= GLOBAL_FAIL_LIMIT:
            raise AppError("otp_locked", "Hệ thống tạm khoá xác minh mã, vui lòng thử lại sau", 429)
        async with r.pipeline(transaction=True) as pipe:
            stored, attempts = await pipe.hget(key, "hash").hincrby(key, "attempts", 1).execute()
        if stored is None or attempts > MAX_ATTEMPTS:
            await r.delete(key)  # hết hạn (xoá luôn dòng hincrby vừa tạo) hoặc đã thử quá số lần
            raise _invalid()
        if not hmac.compare_digest(stored, _hash(email, purpose, code)):
            async with r.pipeline(transaction=True) as pipe:
                await pipe.incr(GLOBAL_FAIL_KEY).expire(GLOBAL_FAIL_KEY, GLOBAL_FAIL_WINDOW_SECONDS, nx=True).execute()
            raise _invalid()
        # Mã dùng một lần: chỉ request nào xoá được key mới thắng (hai request cùng mã chạy song song).
        if await r.delete(key) != 1:
            raise _invalid()
