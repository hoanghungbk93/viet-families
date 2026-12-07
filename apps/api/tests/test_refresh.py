import asyncio
from datetime import timedelta

from sqlalchemy import func, select, update

from app.api import auth as auth_api
from app.core import security
from app.models import RefreshToken
from tests.factories import client_at, login, make_user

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
