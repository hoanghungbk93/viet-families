import ipaddress
import logging

from fastapi import Request
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import settings
from app.core.errors import AppError, error_body
from app.core.redis import redis_client
from app.core.security import decode_access_token

log = logging.getLogger("app.ratelimit")

# Cửa sổ cố định: INCR + đặt hạn ở lần đầu trong một bước, nên đợt song song không vượt được giới hạn.
_HIT_LUA = """
local n = redis.call('INCR', KEYS[1])
if n == 1 or redis.call('TTL', KEYS[1]) < 0 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
end
return n
"""
_WINDOW = 60


def _trusted(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for proxy in settings.trusted_proxies:
        try:
            if addr in ipaddress.ip_network(proxy, strict=False):
                return True
        except ValueError:
            continue
    return False


def client_ip(request: Request) -> str:
    """IP của client. Chỉ tin X-Forwarded-For khi peer là proxy đã khai trong `trusted_proxies`;
    khi đó lấy địa chỉ ngoài cùng bên phải không thuộc proxy tin cậy."""
    peer = request.client.host if request.client else "unknown"
    if not _trusted(peer):
        return peer
    hops = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
    for hop in reversed(hops):
        if not _trusted(hop):
            return hop
    return peer


async def hit(key: str, limit: int, window: int, fail_closed: bool) -> bool:
    """Ghi một lượt; True nếu còn trong giới hạn. Redis lỗi: fail_closed -> 503, ngược lại cho qua."""
    try:
        count = await redis_client.eval(_HIT_LUA, 1, key, window)
    except (RedisError, OSError) as exc:
        if fail_closed:
            log.warning("redis unavailable on rate limit (closed): %r", exc)
            raise AppError("unavailable", "Hệ thống đang bận, vui lòng thử lại sau ít phút", 503) from None
        log.warning("redis unavailable on rate limit (open): %r", exc)
        return True
    return int(count) <= limit


async def retry_after(key: str) -> int:
    """Số giây còn lại của cửa sổ (tối thiểu 1) để đặt Retry-After."""
    try:
        ttl = await redis_client.ttl(key)
    except (RedisError, OSError):
        return _WINDOW
    return ttl if ttl > 0 else 1


def _user_id(scope: Scope) -> str | None:
    for name, value in scope.get("headers", []):
        if name == b"authorization":
            scheme, _, token = value.decode("latin-1").partition(" ")
            if scheme.lower() != "bearer":
                return None
            try:
                return str(decode_access_token(token.strip())["sub"])
            except AppError:
                return None
    return None


class RateLimitMiddleware:
    """Giới hạn theo IP cho /api/v1/auth/ (đóng khi Redis lỗi), theo người dùng cho /api/v1/ còn lại (mở)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if scope["type"] != "http" or not path.startswith("/api/v1/"):
            await self.app(scope, receive, send)
            return
        ip = client_ip(Request(scope))
        if path.startswith("/api/v1/auth/"):
            key, limit, closed = f"rl:auth:{ip}", settings.rate_limit_auth_per_minute, True
        else:
            uid = _user_id(scope)
            key = f"rl:user:{uid}" if uid else f"rl:ip:{ip}"
            limit, closed = settings.rate_limit_user_per_minute, False
        try:
            allowed = await hit(key, limit, _WINDOW, closed)
        except AppError as exc:
            await self._reply(scope, receive, send, exc.status, exc.code, exc.message, None)
            return
        if not allowed:
            wait = str(await retry_after(key))
            await self._reply(
                scope, receive, send, 429, "rate_limited", "Bạn thao tác quá nhanh, vui lòng thử lại sau", {"Retry-After": wait}
            )
            return
        await self.app(scope, receive, send)

    @staticmethod
    async def _reply(
        scope: Scope, receive: Receive, send: Send, status: int, code: str, message: str, headers: dict[str, str] | None
    ) -> None:
        await JSONResponse(error_body(code, message), status_code=status, headers=headers)(scope, receive, send)
