"""Chống dò mật khẩu.

- Theo (email, IP): sai `login_fail_threshold` lần trong `login_fail_window_seconds` thì khoá cặp đó
  cùng khoảng thời gian (429 `login_locked`).
- Theo email trên mọi IP: không khoá cứng (kẻ xấu không khoá được email nạn nhân), chỉ làm chậm dần.
Redis lỗi thì trả 503 (tuyến auth đóng).
"""

from app.core.config import settings
from app.core.errors import AppError
from app.core.redis import redis_or_503

EMAIL_WINDOW_SECONDS = 3600
FREE_FAILURES = 5
MAX_DELAY_SECONDS = 8.0


def _pair_key(email: str, ip: str) -> str:
    return f"lf:{email}:{ip}"


def _email_key(email: str) -> str:
    return f"lfe:{email}"


def delay_seconds(email_failures: int) -> float:
    if email_failures <= FREE_FAILURES:
        return 0.0
    return min(2.0 ** (email_failures - FREE_FAILURES - 1), MAX_DELAY_SECONDS)


async def check(email: str, ip: str) -> None:
    """Giữ chỗ một lượt thử cho (email, IP) bằng INCR nguyên tử *trước* khi kiểm mật khẩu, để một loạt
    request song song không lọt qua ngưỡng. Lượt đúng mật khẩu được xoá ở record_success."""
    key = _pair_key(email, ip)
    threshold, window = settings.login_fail_threshold, settings.login_fail_window_seconds
    async with redis_or_503() as r:
        async with r.pipeline(transaction=True) as pipe:
            count, _, ttl = await pipe.incr(key).expire(key, window, nx=True).ttl(key).execute()
        if count == threshold:
            await r.expire(key, window)  # lượt cuối được phép: khoá đủ 15 phút tính từ lúc này
            ttl = window
    if count > threshold:
        raise AppError(
            "login_locked",
            "Bạn đã nhập sai quá nhiều lần, vui lòng thử lại sau 15 phút",
            429,
            headers={"Retry-After": str(max(int(ttl), 1))},
        )


async def email_failures(email: str) -> int:
    async with redis_or_503() as r:
        return int(await r.get(_email_key(email)) or 0)


async def record_failure(email: str, ip: str) -> int:
    """Lượt (email, IP) đã được tính ở check(); ở đây chỉ đếm theo email để làm chậm."""
    by_email = _email_key(email)
    async with redis_or_503() as r:
        async with r.pipeline(transaction=True) as pipe:
            email_count, _ = await pipe.incr(by_email).expire(by_email, EMAIL_WINDOW_SECONDS, nx=True).execute()
    return int(email_count)


async def record_success(email: str, ip: str) -> None:
    async with redis_or_503() as r:
        await r.delete(_pair_key(email, ip), _email_key(email))
