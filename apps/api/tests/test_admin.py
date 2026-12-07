import asyncio

import pytest
from sqlalchemy import func, select, text

from app.cli import create_admin
from app.core import security
from app.main import app
from app.models import AuditLog, DeviceToken, LiveActivityToken, RefreshToken, User
from tests.factories import DEFAULT_PASSWORD, login, make_user
from tests.test_households import authed, create

API = "/api/v1"


def code(r):
    return r.json()["error"]["code"]


async def admin_h(client, session, **kw):
    return await authed(client, session, role="admin", **kw)


def patch(client, h, uid, active, reason="vi phạm quy định"):
    return client.patch(f"{API}/admin/users/{uid}", json={"is_active": active, "reason": reason}, headers=h)


async def test_non_admin_403(client, session):
    user, h = await authed(client, session)
    for r in (
        await client.get(f"{API}/admin/users", headers=h),
        await client.get(f"{API}/admin/audit", headers=h),
        await client.get(f"{API}/admin/overview", headers=h),
        await patch(client, h, user.id + 1, False),
    ):
        assert r.status_code == 403 and code(r) == "admin_only"
    assert (await client.get(f"{API}/admin/users")).status_code == 401


async def test_deactivate_takes_effect_next_request_and_revokes_refresh(client, session):
    _, h = await admin_h(client, session)
    victim = await make_user(session)
    tok = await login(client, victim.email)
    vh = {"Authorization": f"Bearer {tok.access_token}"}
    session.add_all(
        [
            DeviceToken(user_id=victim.id, expo_token="ExponentPushToken[v1]", platform="ios"),
            LiveActivityToken(user_id=victim.id, kind="start", token="la" * 10),
        ]
    )
    await session.commit()
    assert (await client.get(f"{API}/me", headers=vh)).status_code == 200
    r = await patch(client, h, victim.id, False)
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert (await client.get(f"{API}/me", headers=vh)).status_code == 401
    assert (await client.post(f"{API}/auth/refresh", json={"refresh_token": tok.refresh_token})).status_code == 401
    live = (await session.execute(select(func.count()).select_from(RefreshToken).where(RefreshToken.revoked_at.is_(None), RefreshToken.user_id == victim.id))).scalar_one()
    assert live == 0
    assert (await session.execute(select(func.count()).select_from(DeviceToken).where(DeviceToken.user_id == victim.id))).scalar_one() == 0
    assert (await session.execute(select(func.count()).select_from(LiveActivityToken).where(LiveActivityToken.user_id == victim.id))).scalar_one() == 0
    # mở lại: đăng nhập được, không khôi phục gì
    r = await patch(client, h, victim.id, True)
    assert r.status_code == 200 and r.json()["is_active"] is True
    await login(client, victim.email)


@pytest.mark.parametrize("reason", [None, "", "  ab  ", "x" * 501])
async def test_reason_required(client, session, reason):
    _, h = await admin_h(client, session)
    victim = await make_user(session)
    vid = victim.id
    body = {"is_active": False} if reason is None else {"is_active": False, "reason": reason}
    r = await client.patch(f"{API}/admin/users/{vid}", json=body, headers=h)
    assert r.status_code == 422
    session.expire_all()
    assert (await session.get(User, vid)).is_active is True


async def test_cannot_deactivate_self(client, session):
    me, h = await admin_h(client, session)
    r = await patch(client, h, me.id, False)
    assert r.status_code == 409 and code(r) == "cannot_modify_self"


async def test_unknown_user_404(client, session):
    _, h = await admin_h(client, session)
    assert (await patch(client, h, 999_999, False)).status_code == 404


async def test_admin_self_deactivation_blocked(client, session):
    """Nhánh last_admin của PATCH hiện không tới được qua HTTP (người gọi luôn là admin hoạt động khác đích);
    đoạn tự khoá bị chặn bằng cannot_modify_self. last_admin được phủ ở test_last_admin_cannot_delete_account,
    test_last_admin_rule_direct và test hai admin khoá nhau song song."""
    a, ha = await admin_h(client, session)
    r = await patch(client, ha, a.id, False)
    assert r.status_code == 409 and code(r) == "cannot_modify_self"


async def test_last_admin_rule_direct(client, session):
    a, ha = await admin_h(client, session)
    b = await make_user(session, role="admin")
    r = await patch(client, ha, b.id, False)  # A còn lại -> ok
    assert r.status_code == 200
    # giờ A là admin hoạt động duy nhất; một admin B (đã khoá) không gọi được, nên kiểm bằng service
    from app.core.errors import AppError
    from app.services.admin import lock_admin_set, require_another_active_admin

    rows, n = await lock_admin_set(session, a.id)
    with pytest.raises(AppError) as e:
        require_another_active_admin(rows[a.id], n)
    assert e.value.code == "last_admin" and e.value.status == 409
    await session.rollback()


async def test_two_admins_deactivate_each_other_concurrently(client, session):
    a, ha = await admin_h(client, session)
    b, hb = await admin_h(client, session)
    r1, r2 = await asyncio.gather(patch(client, ha, b.id, False), patch(client, hb, a.id, False))
    statuses = sorted([r1.status_code, r2.status_code])
    assert statuses[0] == 200 and statuses[1] in (401, 409), (r1.text, r2.text)
    session.expire_all()
    active = (await session.execute(select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True)))).scalar_one()
    assert active == 1
    n = (await session.execute(select(func.count()).select_from(AuditLog).where(AuditLog.action == "user_deactivated"))).scalar_one()
    assert n == 1


async def test_last_admin_cannot_delete_account(client, session):
    a, ha = await admin_h(client, session)
    aid = a.id
    r = await client.request("DELETE", f"{API}/me", json={"password": DEFAULT_PASSWORD}, headers=ha)
    assert r.status_code == 409 and code(r) == "last_admin"
    session.expire_all()
    assert await session.get(User, aid) is not None


async def test_admin_can_delete_account_when_another_admin_remains(client, session):
    a, ha = await admin_h(client, session)
    await make_user(session, role="admin")
    r = await client.request("DELETE", f"{API}/me", json={"password": DEFAULT_PASSWORD}, headers=ha)
    assert r.status_code == 204


async def test_two_admins_delete_concurrently_one_remains(client, session):
    a, ha = await admin_h(client, session)
    b, hb = await admin_h(client, session)
    body = {"password": DEFAULT_PASSWORD}
    r1, r2 = await asyncio.gather(
        client.request("DELETE", f"{API}/me", json=body, headers=ha), client.request("DELETE", f"{API}/me", json=body, headers=hb)
    )
    assert sorted([r1.status_code, r2.status_code]) == [204, 409], (r1.text, r2.text)
    session.expire_all()
    assert (await session.execute(select(func.count()).select_from(User).where(User.role == "admin"))).scalar_one() == 1


async def test_delete_vs_deactivate_admins_no_deadlock(client, session):
    a, ha = await admin_h(client, session)
    b, hb = await admin_h(client, session)
    c, hc = await admin_h(client, session)
    body = {"password": DEFAULT_PASSWORD}
    rs = await asyncio.wait_for(
        asyncio.gather(
            client.request("DELETE", f"{API}/me", json=body, headers=hb),
            patch(client, ha, c.id, False),
            patch(client, hc, a.id, False),
        ),
        timeout=20,
    )
    assert all(r.status_code < 500 for r in rs), [r.text for r in rs]
    session.expire_all()
    assert (await session.execute(select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True)))).scalar_one() >= 1


async def test_every_change_audited_with_reason(client, session):
    a, h = await admin_h(client, session)
    victim = await make_user(session)
    await patch(client, h, victim.id, False, reason="  spam nhiều lần  ")
    await patch(client, h, victim.id, True, reason="đã xác minh lại")
    await patch(client, h, victim.id, True, reason="không đổi gì")  # không đổi -> không ghi
    rows = (await session.execute(select(AuditLog).where(AuditLog.target_type == "user").order_by(AuditLog.id))).scalars().all()
    assert [(r.action, r.actor_id, r.target_id, r.data) for r in rows] == [
        ("user_deactivated", a.id, victim.id, {"reason": "spam nhiều lần"}),
        ("user_activated", a.id, victim.id, {"reason": "đã xác minh lại"}),
    ]
    r = await client.get(f"{API}/admin/audit?limit=1", headers=h)
    assert r.status_code == 200
    page = r.json()
    assert page["items"][0]["action"] == "user_activated" and page["next_cursor"]
    r2 = await client.get(f"{API}/admin/audit?limit=1&cursor={page['next_cursor']}", headers=h)
    assert r2.json()["items"][0]["action"] == "user_deactivated"
    assert (await client.get(f"{API}/admin/audit?cursor=zzz", headers=h)).status_code == 422


async def test_noop_returns_state_without_audit(client, session):
    _, h = await admin_h(client, session)
    victim = await make_user(session)
    r = await patch(client, h, victim.id, True)
    assert r.status_code == 200 and r.json()["is_active"] is True
    assert (await session.execute(select(func.count()).select_from(AuditLog))).scalar_one() == 0


async def test_list_users_search_filter_paging(client, session):
    _, h = await admin_h(client, session)
    u1 = await make_user(session, email="lan_100%@mail.com", display_name="Lan")
    u2 = await make_user(session, email="minh@mail.com", display_name="Minh 100%")
    u3 = await make_user(session, email="xlanx@mail.com", display_name="Khác")
    await session.execute(text("UPDATE users SET is_active=false WHERE id=:i"), {"i": u3.id})
    await session.commit()
    _, h2 = await authed(client, session)
    await create(client, h2)

    async def ids(qs):
        r = await client.get(f"{API}/admin/users?{qs}", headers=h)
        assert r.status_code == 200, r.text
        return [u["id"] for u in r.json()["items"]]

    assert await ids("q=lan_100%25") == [u1.id]  # % và _ được thoát, không là ký tự đại diện
    assert await ids("q=100%25") == [u1.id, u2.id]
    assert await ids("q=LAN") == [u1.id, u3.id]
    assert await ids("q=lan&status=inactive") == [u3.id]
    assert await ids("q=%25") == [u1.id, u2.id]
    r = await client.get(f"{API}/admin/users?limit=2", headers=h)
    page = r.json()
    assert len(page["items"]) == 2 and page["next_cursor"]
    nxt = await client.get(f"{API}/admin/users?limit=100&cursor={page['next_cursor']}", headers=h)
    assert nxt.json()["next_cursor"] is None
    allu = page["items"] + nxt.json()["items"]
    assert len({u["id"] for u in allu}) == len(allu)
    by = {u["id"]: u for u in allu}
    assert by[u1.id]["household_count"] == 0
    assert {"id", "email", "display_name", "role", "is_active", "created_at", "household_count"} == set(allu[0])
    assert any(u["household_count"] == 1 for u in allu)
    assert (await client.get(f"{API}/admin/users?limit=101", headers=h)).status_code == 422
    assert (await client.get(f"{API}/admin/users?status=x", headers=h)).status_code == 422


async def test_overview_counts_only(client, session):
    _, h = await admin_h(client, session)
    old = await make_user(session)
    await session.execute(text("UPDATE users SET created_at = now() - interval '30 days', is_active=false WHERE id=:i"), {"i": old.id})
    await session.commit()
    _, h2 = await authed(client, session)
    await create(client, h2)
    r = await client.get(f"{API}/admin/overview", headers=h)
    assert r.status_code == 200
    assert r.json() == {"users": 3, "active_users": 2, "households": 1, "new_users_7d": 2}


async def test_admin_cannot_read_family_data(client, session):
    _, h = await admin_h(client, session)
    paths = {
        (path, m.upper()) for path, ops in app.openapi()["paths"].items() if path.startswith(f"{API}/admin") for m in ops
    }
    assert paths == {
        (f"{API}/admin/users", "GET"),
        (f"{API}/admin/users/{{user_id}}", "PATCH"),
        (f"{API}/admin/audit", "GET"),
        (f"{API}/admin/overview", "GET"),
    }
    r = await client.get(f"{API}/expenses?month=2026-12", headers=h)
    assert r.status_code == 404 and code(r) == "no_household"


async def test_cli_create_and_promote(session, monkeypatch):
    answers = iter(["mat-khau-cli-du-dai-9", "mat-khau-cli-du-dai-9"])
    monkeypatch.setattr("app.cli.getpass.getpass", lambda prompt="": next(answers))
    msg = await create_admin("  Boss@Mail.com ")
    assert "boss@mail.com" in msg and "mat-khau" not in msg
    audits = (await session.execute(select(AuditLog).where(AuditLog.action == "user_promoted_admin"))).scalars().all()
    assert [(x.actor_id, x.data) for x in audits] == [(None, {"via": "cli"})]
    u = (await session.execute(select(User).where(User.email == "boss@mail.com"))).scalar_one()
    assert u.role == "admin" and u.email_verified_at is not None and u.is_active
    assert security.verify_password("mat-khau-cli-du-dai-9", u.password_hash)
    # nâng user có sẵn, giữ mật khẩu
    plain = await make_user(session, verified=False)
    pid, pemail, pw_hash = plain.id, plain.email, plain.password_hash
    await create_admin(pemail.upper())
    session.expire_all()
    p = await session.get(User, pid)
    assert p.role == "admin" and p.email_verified_at is None and p.password_hash == pw_hash
    # tài khoản đang khoá: nâng quyền nhưng KHÔNG mở khoá, có cảnh báo
    await session.execute(text("UPDATE users SET is_active=false WHERE id=:i"), {"i": pid})
    await session.commit()
    msg = await create_admin(pemail)
    session.expire_all()
    assert "khoá" in msg and (await session.get(User, pid)).is_active is False


async def test_cli_rejects_mismatch_and_weak(session, monkeypatch):
    from app.core.errors import AppError

    for pair, expected in ((["mat-khau-cli-du-dai-9", "khac-hoan-toan-123"], "password_mismatch"), (["ngan", "ngan"], "weak_password")):
        it = iter(pair)
        monkeypatch.setattr("app.cli.getpass.getpass", lambda prompt="", it=it: next(it))
        with pytest.raises(AppError) as e:
            await create_admin("new@mail.com")
        assert e.value.code == expected
    assert (await session.execute(select(func.count()).select_from(User))).scalar_one() == 0


async def test_admin_audit_hides_family_data(client, session):
    _, h = await admin_h(client, session)
    _, h2 = await authed(client, session)
    assert (await create(client, h2, name="Nhà Bí Mật")).status_code == 201
    cats = (await client.get(f"{API}/expense-categories", headers=h2)).json()
    body = {"amount_vnd": 123_456, "category_id": cats[0]["id"], "spent_on": "2026-12-05"}
    assert (await client.post(f"{API}/expenses", json=body, headers={**h2, "Idempotency-Key": "k-audit-1"})).status_code == 201
    assert (await session.execute(select(func.count()).select_from(AuditLog))).scalar_one() >= 2
    victim = await make_user(session)
    await patch(client, h, victim.id, False)
    r = await client.get(f"{API}/admin/audit?limit=100", headers=h)
    assert r.status_code == 200
    text_ = r.text
    assert "amount_vnd" not in text_ and "Nhà Bí Mật" not in text_ and "group_id" not in text_
    actions = [i["action"] for i in r.json()["items"]]
    assert actions == ["user_deactivated"]


async def _key_share_nowait(s, user_id: int) -> str | None:
    """Thử lấy khoá KEY SHARE (khoá mà kiểm khoá ngoại lấy) không chờ; trả sqlstate nếu bị chặn."""
    from sqlalchemy.exc import DBAPIError

    try:
        await s.execute(text("SELECT 1 FROM users WHERE id = :id FOR KEY SHARE NOWAIT"), {"id": user_id})
        return None
    except DBAPIError as exc:
        return exc.orig.sqlstate
    finally:
        await s.rollback()


async def test_user_row_locks_do_not_block_fk_checks_except_deleted_row(session):
    """Khoá dòng user là FOR NO KEY UPDATE (INSERT/UPDATE có khoá ngoại tới user vẫn chạy, không deadlock với
    xoá tài khoản); riêng dòng sắp bị DELETE thì FOR UPDATE."""
    from app.api.auth import _lock_user
    from app.core.db import SessionLocal
    from app.services import households
    from app.services.admin import lock_admin_set

    admin = await make_user(session, role="admin")
    target = await make_user(session)
    other = await make_user(session)
    async with SessionLocal() as a, SessionLocal() as b:
        await lock_admin_set(a, target.id, deleting=target.id)
        assert await _key_share_nowait(b, admin.id) is None
        assert await _key_share_nowait(b, target.id) == "55P03"  # lock_not_available
        await a.rollback()
        await lock_admin_set(a, other.id)
        assert await _key_share_nowait(b, admin.id) is None
        assert await _key_share_nowait(b, other.id) is None
        await a.rollback()
        await _lock_user(a, other.id)
        assert await _key_share_nowait(b, other.id) is None
        await a.rollback()
        await households._lock_users(a, [other.id])
        assert await _key_share_nowait(b, other.id) is None
        await a.rollback()
