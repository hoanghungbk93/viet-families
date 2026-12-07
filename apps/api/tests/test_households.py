import asyncio

from sqlalchemy import func, select

from app.core.db import SessionLocal
from app.models import AuditLog, ExpenseCategory, Group, Membership
from app.services import households as svc
from tests.factories import DEFAULT_PASSWORD, login, make_user


async def authed(client, session, **kw):
    user = await make_user(session, **kw)
    tok = await login(client, user.email)
    return user, {"Authorization": f"Bearer {tok.access_token}"}


async def create(client, h, name="Nhà Lan"):
    return await client.post("/api/v1/households", json={"name": name}, headers=h)


async def invite(client, h, max_uses=5) -> str:
    r = await client.post("/api/v1/households/me/invites", json={"max_uses": max_uses}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["code"]


async def join(client, h, code):
    return await client.post("/api/v1/households/join", json={"code": code}, headers=h)


async def test_create_requires_verified_email(client, session):
    _, h = await authed(client, session, verified=False)
    r = await create(client, h)
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "email_not_verified"


async def test_create_adds_owner_and_default_categories(client, session):
    user, h = await authed(client, session)
    r = await create(client, h)
    assert r.status_code == 201
    body = r.json()
    assert body["my_role"] == "owner"
    assert body["members"] == [{"user_id": user.id, "display_name": user.display_name, "role": "owner"}]
    names = (
        await session.execute(select(ExpenseCategory.name).where(ExpenseCategory.group_id == body["id"]).order_by(ExpenseCategory.sort))
    ).scalars().all()
    assert names == ["Ăn uống", "Đi chợ", "Học hành", "Điện nước", "Đi lại", "Y tế", "Hiếu hỉ", "Giỗ chạp", "Mua sắm", "Khác"]
    assert (await client.get("/api/v1/households/me", headers=h)).json()["id"] == body["id"]


async def test_second_household_rejected(client, session):
    _, h = await authed(client, session)
    assert (await create(client, h)).status_code == 201
    r = await create(client, h, "Nhà hai")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "already_in_household"


async def test_no_household_404(client, session):
    _, h = await authed(client, session)
    r = await client.get("/api/v1/households/me", headers=h)
    assert (r.status_code, r.json()["error"]["code"]) == (404, "no_household")


async def test_concurrent_create_one_household_per_user(client, session):
    _, h = await authed(client, session)
    rs = await asyncio.gather(*[create(client, h, f"Nhà {i}") for i in range(4)])
    assert sorted(r.status_code for r in rs) == [201, 409, 409, 409]
    assert (await session.execute(select(func.count()).select_from(Group))).scalar_one() == 1


async def test_owner_cannot_leave_with_members(client, session):
    _, ho = await authed(client, session)
    _, hm = await authed(client, session)
    await create(client, ho)
    assert (await join(client, hm, await invite(client, ho))).status_code == 200
    r = await client.post("/api/v1/households/me/leave", headers=ho)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "must_transfer_owner")


async def test_member_can_leave_and_join_elsewhere(client, session):
    _, ho = await authed(client, session)
    _, hm = await authed(client, session)
    await create(client, ho)
    await join(client, hm, await invite(client, ho))
    assert (await client.post("/api/v1/households/me/leave", headers=hm)).status_code == 204
    assert (await client.get("/api/v1/households/me", headers=hm)).status_code == 404


async def test_last_member_leave_requires_confirm(client, session):
    _, h = await authed(client, session)
    gid = (await create(client, h)).json()["id"]
    r = await client.post("/api/v1/households/me/leave", headers=h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "last_member")
    r = await client.post("/api/v1/households/me/leave?confirm_delete=true", headers=h)
    assert r.status_code == 204
    session.expire_all()
    assert await session.get(Group, gid) is None
    for model in (Membership, ExpenseCategory):
        assert (await session.execute(select(func.count()).select_from(model))).scalar_one() == 0
    assert (await session.execute(select(AuditLog.action).where(AuditLog.action == "household.delete"))).scalar_one()


async def test_transfer_owner_then_old_owner_can_leave(client, session):
    uo, ho = await authed(client, session)
    um, hm = await authed(client, session)
    await create(client, ho)
    await join(client, hm, await invite(client, ho))
    r = await client.post(f"/api/v1/households/me/members/{um.id}/transfer-owner", headers=ho)
    assert r.status_code == 204
    me = (await client.get("/api/v1/households/me", headers=ho)).json()
    assert me["my_role"] == "member"
    assert (await client.get("/api/v1/households/me", headers=hm)).json()["my_role"] == "owner"
    assert (await client.post("/api/v1/households/me/leave", headers=ho)).status_code == 204
    # chủ cũ không còn quyền chủ
    assert (await client.post("/api/v1/households/me/invites", headers=hm)).status_code == 201


async def test_transfer_to_non_member_404(client, session):
    _, ho = await authed(client, session)
    other, _ = await authed(client, session)
    await create(client, ho)
    r = await client.post(f"/api/v1/households/me/members/{other.id}/transfer-owner", headers=ho)
    assert (r.status_code, r.json()["error"]["code"]) == (404, "member_not_found")


async def test_transfer_owner_race_keeps_one_owner(client, session, monkeypatch):
    """Nhà có 2 chủ A, B và thành viên C; A và B cùng rời: đúng một người rời được, Nhà còn chủ."""
    ua, ha = await authed(client, session)
    ub, hb = await authed(client, session)
    uc, hc = await authed(client, session)
    gid = (await create(client, ha)).json()["id"]
    await join(client, hb, await invite(client, ha))
    await join(client, hc, await invite(client, ha))
    ub_id = ub.id
    # hai chủ: dựng thẳng trong DB (mô hình dữ liệu cho phép nhiều chủ; chuyển chủ thì chủ cũ thành thành viên)
    session.expire_all()
    mb = (await session.execute(select(Membership).where(Membership.user_id == ub_id))).scalar_one()
    mb.role = "owner"
    await session.commit()

    real = svc._members

    async def slow_members(s, group_id):
        rows = await real(s, group_id)
        await asyncio.sleep(0.3)  # nới cửa sổ giữa lúc đếm chủ và lúc xoá
        return rows

    monkeypatch.setattr(svc, "_members", slow_members)
    rs = await asyncio.gather(
        client.post("/api/v1/households/me/leave", headers=ha),
        client.post("/api/v1/households/me/leave", headers=hb),
    )
    assert sorted(r.status_code for r in rs) == [204, 409]
    assert next(r for r in rs if r.status_code == 409).json()["error"]["code"] == "must_transfer_owner"
    session.expire_all()
    roles = (await session.execute(select(Membership.role).where(Membership.group_id == gid))).scalars().all()
    assert len(roles) == 2 and "owner" in roles


async def test_member_cannot_manage_invites(client, session):
    _, ho = await authed(client, session)
    _, hm = await authed(client, session)
    await create(client, ho)
    await join(client, hm, await invite(client, ho))
    for method, url in [
        ("POST", "/api/v1/households/me/invites"),
        ("GET", "/api/v1/households/me/invites"),
        ("DELETE", "/api/v1/households/me/invites/1"),
        ("PATCH", "/api/v1/households/me"),
        ("DELETE", "/api/v1/households/me"),
    ]:
        r = await client.request(method, url, headers=hm, json={"name": "x"} if method == "PATCH" else None)
        assert (r.status_code, r.json()["error"]["code"]) == (403, "owner_only"), url


async def test_remove_member_revokes_access(client, session):
    _, ho = await authed(client, session)
    uc, hc = await authed(client, session)
    await create(client, ho)
    await join(client, hc, await invite(client, ho))
    assert (await client.get("/api/v1/households/me", headers=hc)).status_code == 200
    assert (await client.delete(f"/api/v1/households/me/members/{uc.id}", headers=ho)).status_code == 204
    r = await client.get("/api/v1/households/me", headers=hc)
    assert (r.status_code, r.json()["error"]["code"]) == (404, "no_household")


async def test_remove_self_or_stranger_rejected(client, session):
    uo, ho = await authed(client, session)
    other, _ = await authed(client, session)
    await create(client, ho)
    assert (await client.delete(f"/api/v1/households/me/members/{uo.id}", headers=ho)).status_code == 400
    assert (await client.delete(f"/api/v1/households/me/members/{other.id}", headers=ho)).status_code == 404


async def test_rename_and_delete_by_owner(client, session):
    _, ho = await authed(client, session)
    _, hm = await authed(client, session)
    gid = (await create(client, ho)).json()["id"]
    await join(client, hm, await invite(client, ho))
    r = await client.patch("/api/v1/households/me", json={"name": "  Nhà mới "}, headers=ho)
    assert r.json()["name"] == "Nhà mới"
    assert (await client.delete("/api/v1/households/me", headers=ho)).status_code == 204
    session.expire_all()
    assert await session.get(Group, gid) is None
    assert (await client.get("/api/v1/households/me", headers=hm)).status_code == 404


async def test_leave_vs_join_race_does_not_orphan_member(client, session, monkeypatch):
    """Chủ (người cuối) rời Nhà cùng lúc có người nhập mã: không được mất người mới một cách im lặng."""
    _, ho = await authed(client, session)
    _, hn = await authed(client, session)
    await create(client, ho)
    code = await invite(client, ho)
    real = svc._members

    async def slow_members(s, group_id):
        rows = await real(s, group_id)
        await asyncio.sleep(0.3)
        return rows

    monkeypatch.setattr(svc, "_members", slow_members)
    rl, rj = await asyncio.gather(
        client.post("/api/v1/households/me/leave?confirm_delete=true", headers=ho),
        join(client, hn, code),
    )
    session.expire_all()
    if rj.status_code == 200:
        # join thắng: chủ thấy còn người khác nên phải chuyển chủ
        assert rl.status_code == 409
        assert (await session.execute(select(func.count()).select_from(Membership))).scalar_one() == 2
    else:
        assert (rl.status_code, rj.status_code) == (204, 400)
        assert (await session.execute(select(func.count()).select_from(Membership))).scalar_one() == 0


async def test_audit_keeps_no_household_name(client, session):
    _, h = await authed(client, session)
    gid = (await create(client, h, "Nhà Bí Mật")).json()["id"]
    assert (await client.patch("/api/v1/households/me", json={"name": "Tên Mới Bí Mật"}, headers=h)).status_code == 200
    assert (await client.delete("/api/v1/households/me", headers=h)).status_code == 204
    rows = (await session.execute(select(AuditLog).where(AuditLog.target_type == "group").order_by(AuditLog.id))).scalars().all()
    assert [r.action for r in rows] == ["household.create", "household.delete"]
    assert all(r.target_id == gid for r in rows)
    assert rows[1].data == {"reason": "owner_deleted"}
    for r in rows:
        assert "name" not in r.data and "Bí Mật" not in str(r.data)


async def test_household_out_404_when_group_or_membership_vanished(client, session):
    """Nhà bị xoá / người gọi bị mời ra song song giữa lúc ghi và lúc đọc lại: 404, không 500."""
    import pytest

    from app.api.households import _household_out
    from app.core.errors import AppError

    user, h = await authed(client, session)
    other, h2 = await authed(client, session)
    gid = (await create(client, h)).json()["id"]
    for group_id, uid in ((gid + 999, user.id), (gid, other.id)):
        with pytest.raises(AppError) as e:
            await _household_out(session, group_id, uid)
        assert (e.value.code, e.value.status) == ("no_household", 404)


async def test_join_requires_verified_email(client, session):
    _, ho = await authed(client, session)
    await create(client, ho)
    code = await invite(client, ho)
    _, hu = await authed(client, session, verified=False)
    r = await join(client, hu, code)
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "email_not_verified"
    _, hv = await authed(client, session)
    assert (await join(client, hv, code)).status_code == 200  # mã không bị tiêu bởi lần bị từ chối
