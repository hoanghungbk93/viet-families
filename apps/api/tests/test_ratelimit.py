import asyncio

from redis.exceptions import ConnectionError as RedisConnectionError

from app.core import ratelimit
from app.core.config import settings
from app.core.redis import redis_client
from app.core.security import create_access_token
from tests.factories import client_at, login, make_user

LOGIN = {"email": "a@mail.com", "password": "sai-mat-khau-1"}


async def _login_status(c) -> int:
    return (await c.post("/api/v1/auth/login", json=LOGIN)).status_code


async def test_auth_route_limited_per_ip(client, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_auth_per_minute", 3)
    for _ in range(3):
        assert await _login_status(client) != 429
    r = await client.post("/api/v1/auth/login", json=LOGIN)
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "rate_limited"
    assert 1 <= int(r.headers["retry-after"]) <= 60


async def test_api_route_limited_per_user(client, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_user_per_minute", 2)
    h1 = {"Authorization": f"Bearer {create_access_token(1, 'user')}"}
    h2 = {"Authorization": f"Bearer {create_access_token(2, 'user')}"}
    for _ in range(2):
        assert (await client.get("/api/v1/nope", headers=h1)).status_code == 404
    r = await client.get("/api/v1/nope", headers=h1)
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "rate_limited"
    assert "retry-after" in r.headers
    # người dùng khác không bị ảnh hưởng
    assert (await client.get("/api/v1/nope", headers=h2)).status_code == 404


async def test_api_route_without_token_limited_per_ip(client, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_user_per_minute", 1)
    bad = {"Authorization": "Bearer rac-roi"}
    assert (await client.get("/api/v1/nope", headers=bad)).status_code == 404
    assert (await client.get("/api/v1/nope")).status_code == 429


async def test_xff_ignored_from_untrusted_peer(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_auth_per_minute", 1)
    monkeypatch.setattr(settings, "trusted_proxies", [])
    async with client_at("203.0.113.9") as c:
        assert await _login_status(c) != 429
        # đổi XFF không thoát được giới hạn
        r = await c.post("/api/v1/auth/login", json=LOGIN, headers={"X-Forwarded-For": "198.51.100.7"})
        assert r.status_code == 429


async def test_xff_used_from_trusted_proxy(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_auth_per_minute", 1)
    monkeypatch.setattr(settings, "trusted_proxies", ["10.0.0.0/8"])
    async with client_at("10.0.0.5") as c:
        a = {"X-Forwarded-For": "198.51.100.1"}
        b = {"X-Forwarded-For": "198.51.100.2"}
        assert (await c.post("/api/v1/auth/login", json=LOGIN, headers=a)).status_code != 429
        assert (await c.post("/api/v1/auth/login", json=LOGIN, headers=a)).status_code == 429
        assert (await c.post("/api/v1/auth/login", json=LOGIN, headers=b)).status_code != 429


async def test_redis_down_auth_closed_api_open(client, session, monkeypatch):
    user = await make_user(session)
    tok = await login(client, user.email)

    async def boom(*a, **k):
        raise RedisConnectionError("down")

    monkeypatch.setattr(redis_client, "eval", boom)
    r = await client.post("/api/v1/auth/login", json=LOGIN)
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "unavailable"
    h = {"Authorization": f"Bearer {tok.access_token}"}
    r = await client.get("/api/v1/me", headers=h)
    assert r.status_code == 200


async def test_health_not_limited(client, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_auth_per_minute", 1)
    monkeypatch.setattr(settings, "rate_limit_user_per_minute", 1)
    for _ in range(5):
        assert (await client.get("/health")).status_code == 200


async def test_hit_is_atomic_under_parallel_burst():
    results = await asyncio.gather(*(ratelimit.hit("rl:test:burst", 10, 60, fail_closed=True) for _ in range(50)))
    assert sum(results) == 10
    assert 0 < await ratelimit.retry_after("rl:test:burst") <= 60
