import asyncio

from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.api.deps import current_user, require_admin
from app.core import otp, ratelimit, security
from app.core.errors import install_error_handlers
from app.core.redis import redis_client
from app.models import EmailOutbox, User
from tests.factories import DEFAULT_PASSWORD, client_at, latest_code, login, make_user

API = "/api/v1/auth"


async def _register(client, email="an@mail.com", password=DEFAULT_PASSWORD, name="An"):
    return await client.post(f"{API}/register", json={"email": email, "password": password, "display_name": name})


async def _outbox_recipients(session) -> list[str]:
    return list((await session.execute(select(EmailOutbox.to_email).order_by(EmailOutbox.id))).scalars())


async def test_register_normalizes_and_rejects_duplicate(client):
    r = await _register(client, " An@Mail.com ")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["email"] == "an@mail.com"
    assert body["role"] == "user"
    assert body["email_verified"] is False
    assert set(body) == {"id", "email", "display_name", "role", "email_verified"}

    r = await _register(client, "an@mail.com")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "email_taken"

    await login(client, "AN@mail.com")


async def test_register_weak_password_422(client, session):
    r = await _register(client, password="password")
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "weak_password"
    assert (await session.execute(select(User))).first() is None


async def test_register_succeeds_when_send_limit_exhausted(client, session):
    # Kẻ xấu dùng hết lượt gửi mã của email trước khi chủ thật đăng ký.
    for _ in range(3):
        assert (await client.post(f"{API}/email/resend", json={"email": "an@mail.com"})).status_code == 204
    r = await _register(client)
    assert r.status_code == 201, r.text
    assert await _outbox_recipients(session) == []
    await login(client, "an@mail.com")


async def test_register_succeeds_when_redis_down(client, session, monkeypatch):
    async def broken(*args, **kwargs):
        raise ConnectionError("redis down")

    async def allowed(*args, **kwargs):
        return True

    # Middleware rate limit đóng khi Redis lỗi (có test riêng); ở đây chỉ kiểm tra endpoint tự nó không phụ thuộc Redis.
    monkeypatch.setattr(ratelimit, "hit", allowed)
    monkeypatch.setattr(redis_client.connection_pool, "get_connection", broken)
    r = await _register(client)
    assert r.status_code == 201, r.text


async def test_register_queues_verify_email(client, session):
    await _register(client, " An@Mail.com ")
    rows = (await session.execute(select(EmailOutbox))).scalars().all()
    assert len(rows) == 1
    assert rows[0].to_email == "an@mail.com"
    assert "10 phút" in rows[0].body


async def test_verify_email_flow(client, session):
    await _register(client)
    code = await latest_code("an@mail.com")
    r = await client.post(f"{API}/email/verify", json={"email": "an@mail.com", "code": code})
    assert r.status_code == 204, r.text
    verified_at = (
        await session.execute(select(User.email_verified_at).where(User.email == "an@mail.com"))
    ).scalar_one()
    assert verified_at is not None

    # Sai 5 lần thì mã bị huỷ: lần thứ 6 dùng mã đúng vẫn bị từ chối.
    await _register(client, "binh@mail.com")
    code = await latest_code("binh@mail.com")
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        r = await client.post(f"{API}/email/verify", json={"email": "binh@mail.com", "code": wrong})
        assert r.status_code == 400
        assert r.json()["error"]["code"] == "otp_invalid"
    r = await client.post(f"{API}/email/verify", json={"email": "binh@mail.com", "code": code})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "otp_invalid"
    verified_at = (
        await session.execute(select(User.email_verified_at).where(User.email == "binh@mail.com"))
    ).scalar_one()
    assert verified_at is None


async def test_verify_code_single_use(client):
    await _register(client)
    code = await latest_code("an@mail.com")
    r = await client.post(f"{API}/email/verify", json={"email": "an@mail.com", "code": code})
    assert r.status_code == 204
    r = await client.post(f"{API}/email/verify", json={"email": "an@mail.com", "code": code})
    assert r.status_code == 400


async def test_resend_same_reply_and_send_limit(client, session):
    await _register(client)  # lần gửi thứ 1 cho an@mail.com
    for email in ("an@mail.com", "ghost@mail.com"):
        sends_left = 2 if email == "an@mail.com" else 3
        for _ in range(sends_left):
            r = await client.post(f"{API}/email/resend", json={"email": email})
            assert r.status_code == 204
        r = await client.post(f"{API}/email/resend", json={"email": email})
        assert r.status_code == 429
        assert r.json()["error"]["code"] == "rate_limited"
        assert int(r.headers["Retry-After"]) > 0
    assert await _outbox_recipients(session) == ["an@mail.com"] * 3


async def test_otp_ip_lock_blocks_only_that_ip():
    async with client_at("1.1.1.1") as a, client_at("2.2.2.2") as b:
        await _register(a)
        code = await latest_code("an@mail.com")
        wrong = "000000" if code != "000000" else "111111"
        r = await a.post(f"{API}/email/verify", json={"email": "an@mail.com", "code": wrong})
        assert r.status_code == 400
        assert int(await redis_client.get(otp.ip_fail_key("1.1.1.1"))) == 1  # mỗi lần đoán sai tính cho IP đó
        await redis_client.set(otp.ip_fail_key("1.1.1.1"), otp.IP_FAIL_LIMIT, ex=3600)
        r = await a.post(f"{API}/email/verify", json={"email": "an@mail.com", "code": code})
        assert r.status_code == 429
        assert r.json()["error"]["code"] == "otp_locked"
        r = await b.post(f"{API}/email/verify", json={"email": "an@mail.com", "code": code})  # IP khác không bị chặn
        assert r.status_code == 204, r.text


async def test_otp_global_crossing_only_logs(client, caplog):
    await _register(client)
    code = await latest_code("an@mail.com")
    wrong = "000000" if code != "000000" else "111111"
    await redis_client.set(otp.GLOBAL_FAIL_KEY, otp.GLOBAL_WARN_LIMIT - 1, ex=3600)
    with caplog.at_level("WARNING", logger="app.otp"):
        r = await client.post(f"{API}/email/verify", json={"email": "an@mail.com", "code": wrong})
    assert r.status_code == 400
    assert any(rec.levelname == "WARNING" and str(otp.GLOBAL_WARN_LIMIT) in rec.getMessage() for rec in caplog.records)
    await redis_client.set(otp.GLOBAL_FAIL_KEY, otp.GLOBAL_WARN_LIMIT * 10, ex=3600)
    r = await client.post(f"{API}/email/verify", json={"email": "an@mail.com", "code": code})  # không chặn toàn hệ thống
    assert r.status_code == 204, r.text


async def test_login_wrong_and_unknown_same_error(client, session):
    await make_user(session, email="an@mail.com")
    wrong = await client.post(f"{API}/login", json={"email": "an@mail.com", "password": "sai-mat-khau-123"})
    unknown = await client.post(f"{API}/login", json={"email": "ghost@mail.com", "password": "sai-mat-khau-123"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert wrong.json()["error"]["code"] == "invalid_credentials"


async def test_unknown_email_runs_dummy_bcrypt(client, monkeypatch):
    calls: list[str] = []
    real = security.verify_password_async

    async def spy(pw: str, hashed: str) -> bool:
        calls.append(hashed)
        return await real(pw, hashed)

    monkeypatch.setattr(security, "verify_password_async", spy)
    r = await client.post(f"{API}/login", json={"email": "ghost@mail.com", "password": "sai-mat-khau-123"})
    assert r.status_code == 401
    assert calls == [security.DUMMY_HASH]


async def test_inactive_user_cannot_login(client, session):
    user = await make_user(session, email="an@mail.com")
    user.is_active = False
    await session.commit()
    r = await client.post(f"{API}/login", json={"email": "an@mail.com", "password": DEFAULT_PASSWORD})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "invalid_credentials"


async def test_forgot_password_same_reply(client, session):
    await make_user(session, email="an@mail.com")
    r1 = await client.post(f"{API}/password/forgot", json={"email": "an@mail.com"})
    r2 = await client.post(f"{API}/password/forgot", json={"email": "ghost@mail.com"})
    assert r1.status_code == r2.status_code == 204
    assert r1.content == r2.content == b""
    assert await _outbox_recipients(session) == ["an@mail.com"]


async def test_reset_password_revokes_all_refresh(client, session):
    await make_user(session, email="an@mail.com")
    p1 = await login(client, "an@mail.com")
    p2 = await login(client, "an@mail.com")
    await client.post(f"{API}/password/forgot", json={"email": "an@mail.com"})
    code = await latest_code("an@mail.com")
    new_pw = "mat-khau-moi-rat-dai-2"
    r = await client.post(
        f"{API}/password/reset", json={"email": "An@Mail.com", "code": code, "new_password": new_pw}
    )
    assert r.status_code == 204, r.text
    for pair in (p1, p2):
        r = await client.post(f"{API}/refresh", json={"refresh_token": pair.refresh_token})
        assert r.status_code == 401
    await login(client, "an@mail.com", new_pw)
    r = await client.post(f"{API}/login", json={"email": "an@mail.com", "password": DEFAULT_PASSWORD})
    assert r.status_code == 401


async def test_reset_password_wrong_code(client, session):
    await make_user(session, email="an@mail.com")
    await client.post(f"{API}/password/forgot", json={"email": "an@mail.com"})
    code = await latest_code("an@mail.com")
    wrong = "000000" if code != "000000" else "111111"
    r = await client.post(
        f"{API}/password/reset", json={"email": "an@mail.com", "code": wrong, "new_password": "mat-khau-moi-rat-dai-2"}
    )
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "otp_invalid"


def _deps_app() -> FastAPI:
    mini = FastAPI()
    install_error_handlers(mini)

    @mini.get("/whoami")
    async def whoami(user: User = Depends(current_user)) -> dict:
        return {"id": user.id}

    @mini.get("/admin-only")
    async def admin_only(user: User = Depends(require_admin)) -> dict:
        return {"id": user.id}

    return mini


async def test_current_user_reads_db_every_request(session):
    user = await make_user(session)
    admin = await make_user(session, role="admin")
    async with AsyncClient(transport=ASGITransport(app=_deps_app()), base_url="http://test") as c:
        r = await c.get("/whoami")
        assert r.status_code == 401
        r = await c.get("/whoami", headers={"Authorization": "Bearer khong-phai-jwt"})
        assert r.status_code == 401

        token = security.create_access_token(user.id, user.role)
        auth = {"Authorization": f"Bearer {token}"}
        r = await c.get("/whoami", headers=auth)
        assert r.status_code == 200
        assert r.json() == {"id": user.id}

        r = await c.get("/admin-only", headers=auth)
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "admin_only"
        admin_auth = {"Authorization": f"Bearer {security.create_access_token(admin.id, admin.role)}"}
        r = await c.get("/admin-only", headers=admin_auth)
        assert r.status_code == 200

        # Token cũ thôi hiệu lực ngay khi tài khoản bị khoá.
        user.is_active = False
        await session.commit()
        r = await c.get("/whoami", headers=auth)
        assert r.status_code == 401

        # Token mang role=admin nhưng DB nói user thường: tin DB.
        forged = security.create_access_token(admin.id, "admin")
        admin.role = "user"
        await session.commit()
        r = await c.get("/admin-only", headers={"Authorization": f"Bearer {forged}"})
        assert r.status_code == 403


async def test_concurrent_reset_same_code_one_wins(client, session, monkeypatch):
    await make_user(session, email="an@mail.com")
    await client.post(f"{API}/password/forgot", json={"email": "an@mail.com"})
    code = await latest_code("an@mail.com")

    # Nới rộng cửa sổ race: cả hai request đã đọc và so mã xong trước khi xoá mã.
    real_delete = redis_client.delete

    async def slow_delete(*keys):
        await asyncio.sleep(0.1)
        return await real_delete(*keys)

    monkeypatch.setattr(redis_client, "delete", slow_delete)

    async def reset(c, pw):
        return await c.post(f"{API}/password/reset", json={"email": "an@mail.com", "code": code, "new_password": pw})

    async with client_at("127.0.0.2") as c2:
        r1, r2 = await asyncio.gather(reset(client, "mat-khau-moi-rat-dai-2"), reset(c2, "mat-khau-moi-rat-dai-3"))
    assert sorted([r1.status_code, r2.status_code]) == [204, 400]
