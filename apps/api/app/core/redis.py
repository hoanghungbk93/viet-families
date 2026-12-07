import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import redis.asyncio as aioredis
from redis.exceptions import RedisError

from app.core.config import settings
from app.core.errors import AppError

log = logging.getLogger("app.redis")

redis_client = aioredis.from_url(settings.redis_url, decode_responses=True)


@asynccontextmanager
async def redis_or_503() -> AsyncIterator[aioredis.Redis]:
    """Tuyến auth đóng khi Redis lỗi: đổi mọi lỗi Redis thành 503, không cho qua."""
    try:
        yield redis_client
    except (RedisError, OSError) as exc:
        log.warning("redis unavailable on auth path: %r", exc)
        raise AppError("unavailable", "Hệ thống đang bận, vui lòng thử lại sau ít phút", 503) from None
