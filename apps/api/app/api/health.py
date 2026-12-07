import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.core.db import engine
from app.core.redis import redis_client

log = logging.getLogger("app.health")
router = APIRouter()


@router.get("/health")
async def health() -> JSONResponse:
    result = {"db": "ok", "redis": "ok"}
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as exc:
        log.warning("health: db check failed: %r", exc)
        result["db"] = "error"
    try:
        await redis_client.ping()
    except Exception as exc:
        log.warning("health: redis check failed: %r", exc)
        result["redis"] = "error"
    ok = all(v == "ok" for v in result.values())
    return JSONResponse(result, status_code=200 if ok else 503)
