import asyncio

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import SessionLocal
from app.core.errors import install_error_handlers


async def _real_deadlock() -> DBAPIError:
    """Ép Postgres báo deadlock thật (40P01): hai transaction khoá chéo hai dòng."""
    async with SessionLocal() as a, SessionLocal() as b:
        await a.execute(text("CREATE TABLE IF NOT EXISTS dl_probe (id int PRIMARY KEY)"))
        await a.execute(text("INSERT INTO dl_probe VALUES (1), (2) ON CONFLICT DO NOTHING"))
        await a.commit()
        try:
            await a.execute(text("SELECT 1 FROM dl_probe WHERE id = 1 FOR UPDATE"))
            await b.execute(text("SELECT 1 FROM dl_probe WHERE id = 2 FOR UPDATE"))
            results = await asyncio.gather(
                a.execute(text("SELECT 1 FROM dl_probe WHERE id = 2 FOR UPDATE")),
                b.execute(text("SELECT 1 FROM dl_probe WHERE id = 1 FOR UPDATE")),
                return_exceptions=True,
            )
            errors = [r for r in results if isinstance(r, DBAPIError)]
            assert errors, results
            return errors[0]
        finally:
            await a.rollback()
            await b.rollback()
            await a.execute(text("DROP TABLE IF EXISTS dl_probe"))
            await a.commit()


class _Orig(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__(sqlstate)
        self.sqlstate = sqlstate


def _app(exc: Exception) -> FastAPI:
    mini = FastAPI()
    install_error_handlers(mini)

    @mini.get("/boom")
    async def boom() -> None:
        raise exc

    return mini


async def _get(exc: Exception):
    async with AsyncClient(transport=ASGITransport(app=_app(exc), raise_app_exceptions=False), base_url="http://t") as c:
        return await c.get("/boom")


async def test_real_deadlock_maps_to_busy_retry():
    exc = await _real_deadlock()
    r = await _get(exc)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "busy_retry"


@pytest.mark.parametrize("sqlstate", ["40P01", "40001"])
async def test_retryable_sqlstates_map_to_409(sqlstate):
    r = await _get(DBAPIError("SELECT 1", {}, _Orig(sqlstate)))
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "busy_retry"


async def test_other_db_errors_stay_500():
    r = await _get(DBAPIError("SELECT 1", {}, _Orig("23505")))
    assert r.status_code == 500
    assert r.json()["error"]["code"] == "internal_error"
