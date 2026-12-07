import asyncio

import pytest

from app.core import login_guard
from app.core.redis import redis_client
from tests.factories import DEFAULT_PASSWORD, client_at, make_user

LOGIN = "/api/v1/auth/login"
WRONG = "sai-mat-khau-123"


@pytest.fixture(autouse=True)
def sleeps(monkeypatch) -> list[float]:
    """Không chờ thật; ghi lại các lần asyncio.sleep để kiểm độ trễ."""
    calls: list[float] = []
    real_sleep = asyncio.sleep

    async def fake_sleep(delay, *args, **kwargs):
        calls.append(delay)
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    return calls


async def _post(c, email: str, password: str):
    return await c.post(LOGIN, json={"email": email, "password": password})


async def _fail_n(c, email: str, n: int) -> None:
    for _ in range(n):
        r = await _post(c, email, WRONG)
        assert r.status_code == 401, r.text


async def test_lock_after_10_failures_same_ip(session):
    user = await make_user(session)
    async with client_at("1.1.1.1") as c:
        await _fail_n(c, user.email, 10)
        r = await _post(c, user.email, DEFAULT_PASSWORD)
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "login_locked"
    assert 0 < int(r.headers["Retry-After"]) <= 900


async def test_other_ip_not_locked(session):
    user = await make_user(session)
    async with client_at("1.1.1.1") as c:
        await _fail_n(c, user.email, 10)
        assert (await _post(c, user.email, DEFAULT_PASSWORD)).status_code == 429
    async with client_at("2.2.2.2") as c:
        r = await _post(c, user.email, DEFAULT_PASSWORD)
    assert r.status_code == 200, r.text


async def test_success_resets_counter(session):
    user = await make_user(session)
    async with client_at("1.1.1.1") as c:
        await _fail_n(c, user.email, 9)
        assert (await _post(c, user.email, DEFAULT_PASSWORD)).status_code == 200
        await _fail_n(c, user.email, 9)
        r = await _post(c, user.email, DEFAULT_PASSWORD)
    assert r.status_code == 200, r.text


def test_delay_schedule():
    assert [login_guard.delay_seconds(n) for n in range(0, 6)] == [0, 0, 0, 0, 0, 0]
    assert login_guard.delay_seconds(6) == 1
    assert login_guard.delay_seconds(7) == 2
    assert login_guard.delay_seconds(8) == 4
    assert login_guard.delay_seconds(9) == 8
    assert login_guard.delay_seconds(50) == 8


async def test_email_failures_across_ips_delay_not_lock(session, sleeps):
    user = await make_user(session)
    for i in range(20):
        async with client_at(f"10.0.0.{i + 1}") as c:
            r = await _post(c, user.email, WRONG)
        assert r.status_code == 401, r.text
    assert 8 in sleeps
    # Chủ tài khoản vẫn đăng nhập được (chậm, nhưng không bị khoá).
    async with client_at("10.0.1.1") as c:
        r = await _post(c, user.email, DEFAULT_PASSWORD)
    assert r.status_code == 200, r.text


async def test_redis_down_login_503(session, monkeypatch):
    user = await make_user(session)

    async def broken(*args, **kwargs):
        raise ConnectionError("redis down")

    monkeypatch.setattr(redis_client.connection_pool, "get_connection", broken)
    async with client_at("1.1.1.1") as c:
        r = await _post(c, user.email, DEFAULT_PASSWORD)
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "unavailable"


async def test_parallel_burst_cannot_pass_lock(session):
    user = await make_user(session)
    async with client_at("1.1.1.1") as c:
        results = await asyncio.gather(*(_post(c, user.email, WRONG) for _ in range(20)))
    codes = sorted(r.status_code for r in results)
    assert codes.count(401) == 10
    assert codes.count(429) == 20 - codes.count(401)
    assert all(r.json()["error"]["code"] == "login_locked" for r in results if r.status_code == 429)
