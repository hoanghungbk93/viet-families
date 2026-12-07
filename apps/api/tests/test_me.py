import asyncio

import pytest
from sqlalchemy import func, select, text

from app.models import AuditLog, Expense, Group, Membership, RefreshToken, User
from tests.factories import DEFAULT_PASSWORD, login, make_user
from tests.test_expenses import home, second_member, spend
from tests.test_households import authed, create

API = "/api/v1"
NEW_PASSWORD = "mat-khau-moi-du-dai-2"


def code(r):
    return r.json()["error"]["code"]


async def test_get_and_patch_me(client, session):
    user, h = await authed(client, session)
    r = await client.get(f"{API}/me", headers=h)
    assert r.status_code == 200
    assert r.json() == {
        "id": user.id,
        "email": user.email,
        "display_name": user.display_name,
        "role": "user",
        "email_verified": True,
        "household_id": None,
    }
    group_id = (await create(client, h)).json()["id"]
    assert (await client.get(f"{API}/me", headers=h)).json()["household_id"] == group_id
    r = await client.patch(f"{API}/me", json={"display_name": "  Lan Anh  "}, headers=h)
    assert r.status_code == 200 and r.json()["display_name"] == "Lan Anh"
    assert (await client.get(f"{API}/me", headers=h)).json()["display_name"] == "Lan Anh"


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
async def test_patch_me_validates_name(client, session, name):
    _, h = await authed(client, session)
    assert (await client.patch(f"{API}/me", json={"display_name": name}, headers=h)).status_code == 422


async def test_me_requires_auth(client):
    assert (await client.get(f"{API}/me")).status_code == 401
    assert (await client.request("DELETE", f"{API}/me", json={"password": "x"})).status_code == 401


async def test_change_password_revokes_others_returns_new_pair(client, session):
    user = await make_user(session)
    t1 = await login(client, user.email)
    t2 = await login(client, user.email)
    h = {"Authorization": f"Bearer {t1.access_token}"}
    body = {"old_password": DEFAULT_PASSWORD, "new_password": NEW_PASSWORD}
    r = await client.post(f"{API}/me/password", json=body, headers=h)
    assert r.status_code == 200, r.text
    new = r.json()
    assert new["token_type"] == "bearer" and new["refresh_token"] not in (t1.refresh_token, t2.refresh_token)
    for old in (t1, t2):
        rr = await client.post(f"{API}/auth/refresh", json={"refresh_token": old.refresh_token})
        assert rr.status_code == 401
    rr = await client.post(f"{API}/auth/refresh", json={"refresh_token": new["refresh_token"]})
    assert rr.status_code == 200
    live = (
        await session.execute(
            select(func.count()).select_from(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        )
    ).scalar_one()
    assert live == 1  # chỉ còn token vừa xoay
    # mật khẩu cũ hết dùng, mới dùng được
    bad = await client.post(f"{API}/auth/login", json={"email": user.email, "password": DEFAULT_PASSWORD})
    assert bad.status_code == 401
    await login(client, user.email, NEW_PASSWORD)


async def test_change_password_wrong_old_and_weak_new(client, session):
    user, h = await authed(client, session)
    r = await client.post(f"{API}/me/password", json={"old_password": "sai-mat-khau-1", "new_password": NEW_PASSWORD}, headers=h)
    assert r.status_code == 403 and code(r) == "wrong_password"  # không phải 401: app sẽ refresh rồi gửi lại
    r = await client.post(f"{API}/me/password", json={"old_password": DEFAULT_PASSWORD, "new_password": "123"}, headers=h)
    assert r.status_code == 422 and code(r) == "weak_password"
    await login(client, user.email)  # mật khẩu không đổi


async def test_change_password_race_with_reset_keeps_reset_hash(client, session, monkeypatch):
    """Mật khẩu bị đổi (reset) giữa lúc bcrypt chạy thì đổi-mật-khẩu thất bại, không ghi đè."""
    from app.core import security
    from app.core.db import SessionLocal

    user, h = await authed(client, session)
    real = security.hash_password_async

    async def slow_hash(pw):
        out = await real(pw)
        async with SessionLocal() as s2:
            await s2.execute(text("UPDATE users SET password_hash = :h WHERE id = :i"), {"h": await real("mat-khau-reset-3"), "i": user.id})
            await s2.commit()
        return out

    monkeypatch.setattr(security, "hash_password_async", slow_hash)
    r = await client.post(f"{API}/me/password", json={"old_password": DEFAULT_PASSWORD, "new_password": NEW_PASSWORD}, headers=h)
    monkeypatch.undo()
    assert r.status_code == 403 and code(r) == "wrong_password"  # không phải 401: app sẽ refresh rồi gửi lại
    await login(client, user.email, "mat-khau-reset-3")


async def test_delete_requires_password(client, session):
    user, h = await authed(client, session)
    r = await client.request("DELETE", f"{API}/me", json={"password": "sai-mat-khau-1"}, headers=h)
    assert r.status_code == 403 and code(r) == "wrong_password"  # không phải 401: app sẽ refresh rồi gửi lại
    assert await session.get(User, user.id) is not None
    r = await client.request("DELETE", f"{API}/me", json={}, headers=h)
    assert r.status_code == 422


async def test_delete_without_household(client, session):
    user, h = await authed(client, session)
    uid, email = user.id, user.email
    r = await client.request("DELETE", f"{API}/me", json={"password": DEFAULT_PASSWORD}, headers=h)
    assert r.status_code == 204
    session.expire_all()
    assert await session.get(User, uid) is None
    assert (await client.get(f"{API}/me", headers=h)).status_code == 401
    audit = (await session.execute(select(AuditLog).where(AuditLog.action == "account_deleted"))).scalar_one()
    assert audit.actor_id is None and audit.data == {"user_id": uid}
    assert email not in str(audit.data)


async def test_delete_sole_owner_with_members_409(client, session):
    owner, h, _ = await home(client, session)
    member, h2 = await second_member(client, session, h)
    oid, mid = owner.id, member.id
    r = await client.request("DELETE", f"{API}/me", json={"password": DEFAULT_PASSWORD}, headers=h)
    assert r.status_code == 409 and code(r) == "must_transfer_owner"
    session.expire_all()
    assert await session.get(User, oid) is not None
    assert (await session.execute(select(func.count()).select_from(Membership))).scalar_one() == 2
    # chuyển quyền xong thì xoá được
    r = await client.post(f"{API}/households/me/members/{mid}/transfer-owner", headers=h)
    assert r.status_code == 204, r.text
    r = await client.request("DELETE", f"{API}/me", json={"password": DEFAULT_PASSWORD}, headers=h)
    assert r.status_code == 204


async def test_delete_member_keeps_household_data(client, session):
    owner, h, cat = await home(client, session)
    member, h2 = await second_member(client, session, h)
    mid, oid = member.id, owner.id
    await spend(client, h, cat, "a", amount=100_000)
    await spend(client, h, cat, "b", amount=50_000, paid_by_user_id=member.id)
    await spend(client, h2, cat, "c", amount=7_000)
    r = await client.request("DELETE", f"{API}/me", json={"password": DEFAULT_PASSWORD}, headers=h2)
    assert r.status_code == 204, r.text
    session.expire_all()
    assert await session.get(User, mid) is None
    exps = (await session.execute(select(Expense).order_by(Expense.id))).scalars().all()
    assert len(exps) == 3
    assert sum(1 for e in exps if e.paid_by_user_id is None) == 2  # 50k và 7k (người trả mặc định là người tạo)
    assert sum(e.created_by is None for e in exps) == 1
    assert all(e.created_by in (oid, None) for e in exps)
    s = (await client.get(f"{API}/expenses/summary?month=2026-12", headers=h)).json()
    assert s["total"] == 157_000
    left = [p for p in s["by_payer"] if p["user_id"] is None]
    assert len(left) == 1 and left[0]["display_name"] == "Thành viên đã rời" and left[0]["total"] == 57_000
    assert (await session.execute(select(func.count()).select_from(Membership))).scalar_one() == 1
    assert (await session.execute(select(func.count()).select_from(Group))).scalar_one() == 1
    # token của người đã xoá không còn dùng được
    assert (await client.get(f"{API}/me", headers=h2)).status_code == 401


async def test_delete_owner_when_another_owner_exists(client, session):
    owner, h, _ = await home(client, session)
    member, h2 = await second_member(client, session, h)
    await session.execute(text("UPDATE memberships SET role='owner' WHERE user_id=:i"), {"i": member.id})
    await session.commit()
    r = await client.request("DELETE", f"{API}/me", json={"password": DEFAULT_PASSWORD}, headers=h)
    assert r.status_code == 204


async def test_delete_last_member_deletes_household(client, session):
    user, h, cat = await home(client, session)
    uid = user.id
    await spend(client, h, cat, "a")
    await client.post(f"{API}/households/me/invites", json={"max_uses": 2}, headers=h)
    gid = (await client.get(f"{API}/me", headers=h)).json()["household_id"]
    await session.execute(text("INSERT INTO people (group_id, full_name, created_at, updated_at) VALUES (:g, 'A', now(), now()), (:g, 'B', now(), now())"), {"g": gid})
    pids = (await session.execute(text("SELECT id FROM people ORDER BY id"))).scalars().all()
    await session.execute(
        text("INSERT INTO relationships (group_id, kind, a_person_id, b_person_id) VALUES (:g, 'spouse', :a, :b)"),
        {"g": gid, "a": pids[0], "b": pids[1]},
    )
    await session.execute(
        text("INSERT INTO schedules (group_id, person_id, title, weekday, start_time, end_time, valid_from, created_at, updated_at) VALUES (:g, :p, 'Học', 1, '08:00', '09:00', '2026-12-01', now(), now())"),
        {"g": gid, "p": pids[0]},
    )
    await session.execute(
        text("INSERT INTO schedule_exceptions (schedule_id, date, kind) SELECT id, '2026-12-08', 'cancel' FROM schedules")
    )
    await session.commit()
    for table in ("groups", "memberships", "expense_categories", "expenses", "invites", "people", "relationships", "schedules", "schedule_exceptions"):
        assert (await session.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() > 0, table
    r = await client.request("DELETE", f"{API}/me", json={"password": DEFAULT_PASSWORD}, headers=h)
    assert r.status_code == 204, r.text
    session.expire_all()
    for table in ("groups", "memberships", "expense_categories", "expenses", "invites", "people", "relationships", "schedules", "schedule_exceptions"):
        n = (await session.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
        assert n == 0, table
    audits = (await session.execute(select(AuditLog.action).order_by(AuditLog.id))).scalars().all()
    assert "household.delete" in audits and "account_deleted" in audits
    assert await session.get(User, uid) is None


async def test_delete_revokes_refresh_tokens(client, session):
    user = await make_user(session)
    t1 = await login(client, user.email)
    t2 = await login(client, user.email)
    h = {"Authorization": f"Bearer {t1.access_token}"}
    r = await client.request("DELETE", f"{API}/me", json={"password": DEFAULT_PASSWORD}, headers=h)
    assert r.status_code == 204
    for t in (t1, t2):
        assert (await client.post(f"{API}/auth/refresh", json={"refresh_token": t.refresh_token})).status_code == 401
    assert (await session.execute(select(func.count()).select_from(RefreshToken))).scalar_one() == 0


async def test_delete_revokes_tokens_and_devices(client, session):
    user = await make_user(session)
    t1 = await login(client, user.email)
    h = {"Authorization": f"Bearer {t1.access_token}"}
    await session.execute(text("INSERT INTO device_tokens (user_id, platform, expo_token, updated_at) VALUES (:i, 'ios', 'ExponentPushToken[x]', now())"), {"i": user.id})
    await session.commit()
    r = await client.request("DELETE", f"{API}/me", json={"password": DEFAULT_PASSWORD}, headers=h)
    assert r.status_code == 204
    assert (await client.post(f"{API}/auth/refresh", json={"refresh_token": t1.refresh_token})).status_code == 401
    assert (await session.execute(text("SELECT count(*) FROM device_tokens WHERE user_id = :i"), {"i": user.id})).scalar_one() == 0


async def test_delete_vs_transfer_race(client, session):
    """Chủ nhà xoá tài khoản cùng lúc chuyển quyền cho thành viên: không bao giờ để Nhà không có chủ."""
    owner, h, _ = await home(client, session)
    member, h2 = await second_member(client, session, h)
    oid = owner.id
    d = client.request("DELETE", f"{API}/me", json={"password": DEFAULT_PASSWORD}, headers=h)
    t = client.post(f"{API}/households/me/members/{member.id}/transfer-owner", headers=h)
    rd, rt = await asyncio.gather(d, t)
    assert rd.status_code in (204, 409) and rt.status_code in (204, 404, 403), (rd.text, rt.text)
    session.expire_all()
    owners = (await session.execute(select(func.count()).select_from(Membership).where(Membership.role == "owner"))).scalar_one()
    assert owners == 1
    if rd.status_code == 204:
        assert rt.status_code == 204  # chuyển quyền trước, xoá sau
        assert await session.get(User, oid) is None
    else:
        assert await session.get(User, oid) is not None


async def test_two_last_members_delete_concurrently(client, session):
    owner, h, _ = await home(client, session)
    member, h2 = await second_member(client, session, h)
    await session.execute(text("UPDATE memberships SET role='owner' WHERE user_id=:i"), {"i": member.id})
    await session.commit()
    r1, r2 = await asyncio.gather(
        client.request("DELETE", f"{API}/me", json={"password": DEFAULT_PASSWORD}, headers=h),
        client.request("DELETE", f"{API}/me", json={"password": DEFAULT_PASSWORD}, headers=h2),
    )
    assert (r1.status_code, r2.status_code) == (204, 204), (r1.text, r2.text)
    session.expire_all()
    assert (await session.execute(select(func.count()).select_from(Group))).scalar_one() == 0
    assert (await session.execute(select(func.count()).select_from(User))).scalar_one() == 0


async def test_member_delete_survives_owner_deleting_household(client, session):
    """Chủ nhà xoá Nhà (giữ khoá group) trong lúc thành viên xoá tài khoản: vẫn 204 và user biến mất."""
    from app.core.db import SessionLocal

    owner, h, _ = await home(client, session)
    member, h2 = await second_member(client, session, h)
    mid = member.id
    async with SessionLocal() as s2:
        await s2.execute(text("SELECT id FROM groups FOR UPDATE"))
        await s2.execute(text("DELETE FROM groups"))  # chưa commit: membership của thành viên cũng chưa biến mất
        task = asyncio.create_task(client.request("DELETE", f"{API}/me", json={"password": DEFAULT_PASSWORD}, headers=h2))
        await asyncio.sleep(0.5)
        assert not task.done()  # đang chờ khoá group
        await s2.commit()
    r = await task
    assert r.status_code == 204, r.text
    session.expire_all()
    assert await session.get(User, mid) is None


async def test_double_delete_one_204_one_audit(client, session):
    user, h = await authed(client, session)
    body = {"password": DEFAULT_PASSWORD}
    r1, r2 = await asyncio.gather(
        client.request("DELETE", f"{API}/me", json=body, headers=h), client.request("DELETE", f"{API}/me", json=body, headers=h)
    )
    assert sorted([r1.status_code, r2.status_code]) == [204, 401], (r1.text, r2.text)
    n = (await session.execute(select(func.count()).select_from(AuditLog).where(AuditLog.action == "account_deleted"))).scalar_one()
    assert n == 1
