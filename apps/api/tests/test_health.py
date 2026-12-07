async def test_health_ok(client):
    r = await client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"db": "ok", "redis": "ok"}


async def test_unknown_route_error_shape(client):
    r = await client.get("/api/v1/nope")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


async def test_health_503_when_db_fails(client, monkeypatch, caplog):
    from app.api import health

    class Boom:
        def connect(self):
            raise RuntimeError("db down")

    monkeypatch.setattr(health, "engine", Boom())
    r = await client.get("/health")
    assert r.status_code == 503
    assert r.json() == {"db": "error", "redis": "ok"}
    assert "db check failed" in caplog.text


async def test_health_503_when_redis_fails(client, monkeypatch):
    from app.api import health

    async def bad_ping():
        raise RuntimeError("redis down")

    monkeypatch.setattr(health.redis_client, "ping", bad_ping)
    r = await client.get("/health")
    assert r.status_code == 503
    assert r.json() == {"db": "ok", "redis": "error"}
