import asyncio
from datetime import timedelta

from sqlalchemy import func, select, update

from app.api import auth as auth_api
from app.core import security
from app.models import RefreshToken
from tests.factories import client_at, latest_code, login, make_user

REFRESH = "/api/v1/auth/refresh"


async def _refresh(client, raw: str):
    return await client.post(REFRESH, json={"refresh_token": raw})


async def _row(session, raw: str) -> RefreshToken:
    stmt = select(RefreshToken).where(RefreshToken.token_hash == security.hash_token(raw))
    return (await session.execute(stmt.execution_options(populate_existing=True))).scalar_one()


async def test_rotation_returns_new_pair_and_revokes_old(client, session):
    user = await make_user(session)
    a = await login(client, user.email)
    r = await _refresh(client, a.refresh_token)
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["token_type"] == "bearer"
    assert b["refresh_token"] != a.refresh_token
    assert security.decode_access_token(b["access_token"])["sub"] == str(user.id)

    old = await _row(session, a.refresh_token)
    new = await _row(session, b["refresh_token"])
    assert old.revoked_at is not None
    assert old.replaced_by_id == new.id
    assert new.revoked_at is None
    assert new.family_id == old.family_id

    r = await _refresh(client, a.refresh_token)
    assert r.status_code == 401


async def test_login_starts_new_family(client, session):
    user = await make_user(session)
    a = await login(client, user.email)
    b = await login(client, user.email)
    assert (await _row(session, a.refresh_token)).family_id != (await _row(session, b.refresh_token)).family_id


async def test_reuse_after_grace_revokes_family(client, session):
    user = await make_user(session)
    a = await login(client, user.email)
    other = await login(client, user.email)
    r = await _refresh(client, a.refresh_token)
    b = r.json()["refresh_token"]

    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.token_hash == security.hash_token(a.refresh_token))
        .values(revoked_at=RefreshToken.revoked_at - timedelta(seconds=11))
    )
    await session.commit()

    r = await _refresh(client, a.refresh_token)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "refresh_reused"

    r = await _refresh(client, b)
    assert r.status_code == 401
    assert (await _row(session, b)).revoked_at is not None  # đã commit, không bị rollback

    r = await _refresh(client, other.refresh_token)
    assert r.status_code == 200


async def test_reuse_within_grace_does_not_revoke_family(client, session):
    user = await make_user(session)
    a = await login(client, user.email)
    b = (await _refresh(client, a.refresh_token)).json()["refresh_token"]

    r = await _refresh(client, a.refresh_token)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "refresh_superseded"

    r = await _refresh(client, b)
    assert r.status_code == 200


async def test_concurrent_refresh_one_wins(client, session, monkeypatch):
    user = await make_user(session)
    a = await login(client, user.email)
    family_id = (await _row(session, a.refresh_token)).family_id

    # Nới rộng cửa sổ race: chờ sau khi đã đọc (và khoá) dòng token, trước khi xoay.
    real_issue = auth_api._issue

    async def slow_issue(*args, **kwargs):
        await asyncio.sleep(0.2)
        return await real_issue(*args, **kwargs)

    monkeypatch.setattr(auth_api, "_issue", slow_issue)

    async with client_at("127.0.0.2") as c2:
        r1, r2 = await asyncio.gather(_refresh(client, a.refresh_token), _refresh(c2, a.refresh_token))
    assert sorted([r1.status_code, r2.status_code]) == [200, 401]
    loser = r1 if r1.status_code == 401 else r2
    assert loser.json()["error"]["code"] == "refresh_superseded"

    issued = (
        await session.execute(select(func.count()).select_from(RefreshToken).where(RefreshToken.family_id == family_id))
    ).scalar_one()
    assert issued == 2  # token gốc + đúng 1 token mới


async def test_logout_revokes(client, session):
    user = await make_user(session)
    a = await login(client, user.email)
    r = await client.post("/api/v1/auth/logout", json={"refresh_token": a.refresh_token})
    assert r.status_code == 204
    r = await _refresh(client, a.refresh_token)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "invalid_refresh_token"
    # Logout lần nữa hoặc với token lạ vẫn 204.
    r = await client.post("/api/v1/auth/logout", json={"refresh_token": a.refresh_token})
    assert r.status_code == 204
    r = await client.post("/api/v1/auth/logout", json={"refresh_token": "khong-ton-tai"})
    assert r.status_code == 204


async def test_refresh_unknown_and_expired_401(client, session):
    user = await make_user(session)
    a = await login(client, user.email)
    r = await _refresh(client, "khong-ton-tai")
    assert r.status_code == 401
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.token_hash == security.hash_token(a.refresh_token))
        .values(expires_at=func.now() - timedelta(seconds=1))
    )
    await session.commit()
    r = await _refresh(client, a.refresh_token)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "invalid_refresh_token"


async def test_refresh_inactive_user_401(client, session):
    user = await make_user(session)
    a = await login(client, user.email)
    user.is_active = False
    await session.commit()
    r = await _refresh(client, a.refresh_token)
    assert r.status_code == 401


# --- Thu hồi chạy đua với refresh: không được sót token mà refresh song song vừa cấp. ---


def _slow_issue(monkeypatch, seconds: float = 0.5) -> None:
    """Refresh giữ khoá (đã đọc token) thêm `seconds` trước khi cấp token mới."""
    real_issue = auth_api._issue

    async def slow_issue(*args, **kwargs):
        await asyncio.sleep(seconds)
        return await real_issue(*args, **kwargs)

    monkeypatch.setattr(auth_api, "_issue", slow_issue)


async def _after(delay: float, coro):
    await asyncio.sleep(delay)
    return await coro


async def _live_tokens(session, user_id: int) -> int:
    stmt = select(func.count()).select_from(RefreshToken).where(
        RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None)
    )
    return (await session.execute(stmt)).scalar_one()


async def _assert_none_usable(client, session, user_id: int, refresh_response) -> None:
    assert await _live_tokens(session, user_id) == 0
    if refresh_response.status_code == 200:
        r = await _refresh(client, refresh_response.json()["refresh_token"])
        assert r.status_code == 401


async def test_logout_racing_refresh_leaves_no_live_token(client, session, monkeypatch):
    user = await make_user(session)
    a = await login(client, user.email)
    _slow_issue(monkeypatch)
    async with client_at("127.0.0.2") as c2:
        r_refresh, r_logout = await asyncio.gather(
            _refresh(client, a.refresh_token),
            _after(0.1, c2.post("/api/v1/auth/logout", json={"refresh_token": a.refresh_token})),
        )
    assert r_logout.status_code == 204
    await _assert_none_usable(client, session, user.id, r_refresh)


async def test_reset_racing_refresh_leaves_no_live_token(client, session, monkeypatch):
    user = await make_user(session, email="an@mail.com")
    a = await login(client, user.email)
    await client.post("/api/v1/auth/password/forgot", json={"email": user.email})
    code = await latest_code(user.email)
    _slow_issue(monkeypatch)
    body = {"email": user.email, "code": code, "new_password": "mat-khau-moi-rat-dai-2"}
    async with client_at("127.0.0.2") as c2:
        r_refresh, r_reset = await asyncio.gather(
            _refresh(client, a.refresh_token),
            _after(0.05, c2.post("/api/v1/auth/password/reset", json=body)),
        )
    assert r_reset.status_code == 204, r_reset.text
    await _assert_none_usable(client, session, user.id, r_refresh)


async def test_reuse_detection_racing_refresh_leaves_no_live_token(client, session, monkeypatch):
    user = await make_user(session)
    a = await login(client, user.email)
    b = (await _refresh(client, a.refresh_token)).json()["refresh_token"]
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.token_hash == security.hash_token(a.refresh_token))
        .values(revoked_at=RefreshToken.revoked_at - timedelta(seconds=11))
    )
    await session.commit()
    _slow_issue(monkeypatch)
    async with client_at("127.0.0.2") as c2:
        r_refresh, r_reuse = await asyncio.gather(
            _refresh(client, b),  # chủ thật xoay B ...
            _after(0.1, _refresh(c2, a.refresh_token)),  # ... đúng lúc kẻ trộm dùng lại A
        )
    assert r_reuse.status_code == 401
    assert r_reuse.json()["error"]["code"] == "refresh_reused"
    await _assert_none_usable(client, session, user.id, r_refresh)


async def test_login_racing_reset_leaves_no_live_token(client, session, monkeypatch):
    user = await make_user(session, email="an@mail.com")
    await client.post("/api/v1/auth/password/forgot", json={"email": user.email})
    code = await latest_code(user.email)

    # Login kiểm xong mật khẩu cũ rồi chờ; reset commit đúng lúc đó.
    real_verify = security.verify_password_async

    async def slow_verify(pw: str, hashed: str) -> bool:
        ok = await real_verify(pw, hashed)
        await asyncio.sleep(0.5)
        return ok

    monkeypatch.setattr(security, "verify_password_async", slow_verify)
    body = {"email": user.email, "code": code, "new_password": "mat-khau-moi-rat-dai-2"}
    async with client_at("127.0.0.2") as c2:
        r_login, r_reset = await asyncio.gather(
            client.post("/api/v1/auth/login", json={"email": user.email, "password": "mat-khau-du-dai-1"}),
            _after(0.1, c2.post("/api/v1/auth/password/reset", json=body)),
        )
    assert r_reset.status_code == 204, r_reset.text
    assert r_login.status_code == 401
    assert r_login.json()["error"]["code"] == "invalid_credentials"
    assert await _live_tokens(session, user.id) == 0
