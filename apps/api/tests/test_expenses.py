import asyncio
import base64
from datetime import date

import pytest
from sqlalchemy import func, select, text

from app.models import Expense, Membership
from tests.factories import login, make_user
from tests.test_households import authed, create, invite, join

API = "/api/v1"


def code(r):
    return r.json()["error"]["code"]


def im(h, v):
    return {**h, "If-Match": str(v)}


def idem(h, key):
    return {**h, "Idempotency-Key": key}


async def home(client, session):
    user, h = await authed(client, session)
    assert (await create(client, h)).status_code == 201
    cats = (await client.get(f"{API}/expense-categories", headers=h)).json()
    return user, h, cats[0]["id"]


async def spend(client, h, cat, key, amount=50_000, **kw):
    body = {"amount_vnd": amount, "category_id": cat, "spent_on": "2026-12-05", **kw}
    return await client.post(f"{API}/expenses", json=body, headers=idem(h, key))


async def second_member(client, session, h):
    user, h2 = await authed(client, session)
    assert (await join(client, h2, await invite(client, h))).status_code == 200
    return user, h2


@pytest.mark.parametrize("bad", [0, -5, 100_000_000_001, 1.5, "1.000.000", "5000", True, None, 1e3])
async def test_amount_validation(client, session, bad):
    _, h, cat = await home(client, session)
    r = await spend(client, h, cat, "k1", amount=bad)
    assert r.status_code == 422, r.text
    n = (await session.execute(select(func.count()).select_from(Expense))).scalar_one()
    assert n == 0


async def test_amount_bounds_ok(client, session):
    _, h, cat = await home(client, session)
    assert (await spend(client, h, cat, "a", amount=1)).status_code == 201
    assert (await spend(client, h, cat, "b", amount=100_000_000_000)).status_code == 201
    assert (await spend(client, h, cat, "c", amount=100_000_000_001)).status_code == 422
    # PATCH cũng bị chặn
    e = (await spend(client, h, cat, "d")).json()
    for bad in (0, 100_000_000_001, 1.5, "7"):
        r = await client.patch(f"{API}/expenses/{e['id']}", json={"amount_vnd": bad}, headers=im(h, 1))
        assert r.status_code == 422, bad


async def test_idempotency_key_header(client, session):
    _, h, cat = await home(client, session)
    body = {"amount_vnd": 5, "category_id": cat, "spent_on": "2026-12-05"}
    r = await client.post(f"{API}/expenses", json=body, headers=h)
    assert r.status_code == 400 and code(r) == "idempotency_key_required"
    for bad in ("", "x" * 65, "a;b", "a b", "a/b"):
        r = await client.post(f"{API}/expenses", json=body, headers=idem(h, bad))
        assert r.status_code == 400, bad
        assert code(r) in ("idempotency_key_required", "idempotency_key_invalid")
    assert (await client.post(f"{API}/expenses", json=body, headers=idem(h, "x" * 64))).status_code == 201


async def test_idempotent_create_replay_and_conflict(client, session):
    user, h, cat = await home(client, session)
    r1 = await spend(client, h, cat, "key-1", note="chợ")
    assert r1.status_code == 201, r1.text
    assert r1.json()["paid_by_user_id"] == user.id and r1.json()["version"] == 1
    # cùng body (đổi thứ tự khoá) -> 200, đúng dòng cũ
    body = {"note": "chợ", "spent_on": "2026-12-05", "category_id": cat, "amount_vnd": 50_000}
    r2 = await client.post(f"{API}/expenses", json=body, headers=idem(h, "key-1"))
    assert r2.status_code == 200 and r2.json() == r1.json()
    # khác body -> 409
    r3 = await spend(client, h, cat, "key-1", amount=50_001, note="chợ")
    assert r3.status_code == 409 and code(r3) == "idempotency_conflict"
    # ghi rõ paid_by mặc định = người gọi: khác body hash nhưng cùng ý nghĩa -> coi là khác
    n = (await session.execute(select(func.count()).select_from(Expense))).scalar_one()
    assert n == 1
    # key khác -> dòng mới
    assert (await spend(client, h, cat, "key-2")).status_code == 201
    # sau khi xoá mềm, replay trả đúng dòng đã lưu
    assert (await client.delete(f"{API}/expenses/{r1.json()['id']}", headers=im(h, 1))).status_code == 204
    r4 = await spend(client, h, cat, "key-1", note="chợ")
    assert r4.status_code == 200 and r4.json()["id"] == r1.json()["id"]
    assert (await session.execute(select(func.count()).select_from(Expense))).scalar_one() == 2


async def test_idempotency_key_is_per_user(client, session):
    _, h, cat = await home(client, session)
    _, h2 = await second_member(client, session, h)
    a = await spend(client, h, cat, "same")
    b = await spend(client, h2, cat, "same")
    assert a.status_code == 201 and b.status_code == 201 and a.json()["id"] != b.json()["id"]


async def test_idempotent_create_race(client, session, monkeypatch):
    from app.api import expenses as mod

    real = mod._check_refs

    async def slow(*a, **k):
        r = await real(*a, **k)
        await asyncio.sleep(0.2)  # mở rộng cửa sổ giữa lúc đọc và lúc ghi
        return r

    monkeypatch.setattr(mod, "_check_refs", slow)
    _, h, cat = await home(client, session)
    rs = await asyncio.gather(*(spend(client, h, cat, "race") for _ in range(5)))
    assert sorted(r.status_code for r in rs) in ([200] * 4 + [201], )
    assert len({r.json()["id"] for r in rs}) == 1
    assert (await session.execute(select(func.count()).select_from(Expense))).scalar_one() == 1


async def test_concurrent_edit_one_409(client, session, monkeypatch):
    from app.api import expenses as mod

    real = mod._check_refs

    async def slow(*a, **k):
        r = await real(*a, **k)
        await asyncio.sleep(0.2)
        return r

    monkeypatch.setattr(mod, "_check_refs", slow)
    _, h, cat = await home(client, session)
    e = (await spend(client, h, cat, "k")).json()
    rs = await asyncio.gather(
        client.patch(f"{API}/expenses/{e['id']}", json={"amount_vnd": 1000, "category_id": cat}, headers=im(h, 1)),
        client.patch(f"{API}/expenses/{e['id']}", json={"amount_vnd": 2000, "category_id": cat}, headers=im(h, 1)),
    )
    assert sorted(r.status_code for r in rs) == [200, 409]
    assert code(next(r for r in rs if r.status_code == 409)) == "version_conflict"
    cur = (await client.get(f"{API}/expenses", headers=h)).json()["items"][0]
    assert cur["version"] == 2


async def test_stale_patch_and_delete(client, session):
    _, h, cat = await home(client, session)
    e = (await spend(client, h, cat, "k")).json()
    url = f"{API}/expenses/{e['id']}"
    assert (await client.patch(url, json={"note": "a"}, headers={"If-Match": "1"})).status_code == 401
    assert (await client.patch(url, json={"note": "a"}, headers=h)).status_code == 428
    assert (await client.patch(url, json={"note": "a"}, headers=im(h, 1))).status_code == 200
    r = await client.patch(url, json={"note": "b"}, headers=im(h, 1))
    assert r.status_code == 409 and code(r) == "version_conflict"
    assert (await client.delete(url, headers=im(h, 1))).status_code == 409
    assert (await client.delete(url, headers=im(h, 2))).status_code == 204
    assert (await client.delete(url, headers=im(h, 3))).status_code == 404
    assert (await client.patch(url, json={"note": "c"}, headers=im(h, 3))).status_code == 404
    # xoá mềm: dòng vẫn còn trong DB
    row = (await session.execute(select(Expense))).scalar_one()
    assert row.deleted_at is not None


async def test_refs_validation(client, session):
    _, h, cat = await home(client, session)
    other, ho, ocat = await home(client, session)
    r = await spend(client, h, ocat, "k1")  # danh mục Nhà khác
    assert r.status_code == 404
    r = await spend(client, h, cat, "k2", paid_by_user_id=other.id)  # không phải thành viên
    assert r.status_code == 422 and code(r) == "payer_not_member"
    r = await spend(client, h, 999999, "k3")
    assert r.status_code == 404
    e = (await spend(client, h, cat, "k4")).json()
    r = await client.patch(f"{API}/expenses/{e['id']}", json={"category_id": ocat}, headers=im(h, 1))
    assert r.status_code == 404
    r = await client.patch(f"{API}/expenses/{e['id']}", json={"paid_by_user_id": other.id}, headers=im(h, 1))
    assert r.status_code == 422
    # Nhà khác không thấy / không sửa được
    assert (await client.patch(f"{API}/expenses/{e['id']}", json={"note": "x"}, headers=im(ho, 1))).status_code == 404
    assert (await client.delete(f"{API}/expenses/{e['id']}", headers=im(ho, 1))).status_code == 404
    assert (await client.get(f"{API}/expenses", headers=ho)).json()["items"] == []


async def test_categories_crud(client, session):
    _, h, cat = await home(client, session)
    cats = (await client.get(f"{API}/expense-categories", headers=h)).json()
    assert len(cats) == 10
    r = await client.post(f"{API}/expense-categories", json={"name": " Thú cưng ", "icon": "paw"}, headers=h)
    assert r.status_code == 201 and r.json()["name"] == "Thú cưng"
    cid = r.json()["id"]
    r = await client.patch(f"{API}/expense-categories/{cid}", json={"name": "Chó mèo", "sort": 99}, headers=h)
    assert r.status_code == 200 and r.json()["name"] == "Chó mèo" and r.json()["sort"] == 99
    assert (await client.post(f"{API}/expense-categories", json={"name": " ", "icon": "x"}, headers=h)).status_code == 422
    # đang dùng (kể cả khoản đã xoá mềm) -> 409
    e = (await spend(client, h, cid, "k")).json()
    r = await client.delete(f"{API}/expense-categories/{cid}", headers=h)
    assert r.status_code == 409 and code(r) == "category_in_use"
    await client.delete(f"{API}/expenses/{e['id']}", headers=im(h, 1))
    assert (await client.delete(f"{API}/expense-categories/{cid}", headers=h)).status_code == 409
    # chưa dùng -> xoá được
    c2 = (await client.post(f"{API}/expense-categories", json={"name": "Tạm", "icon": "x"}, headers=h)).json()["id"]
    assert (await client.delete(f"{API}/expense-categories/{c2}", headers=h)).status_code == 204
    assert (await client.delete(f"{API}/expense-categories/{c2}", headers=h)).status_code == 404
    # Nhà khác không đụng được
    _, ho, _ = await home(client, session)
    assert (await client.patch(f"{API}/expense-categories/{cid}", json={"name": "x"}, headers=ho)).status_code == 404
    assert (await client.delete(f"{API}/expense-categories/{cid}", headers=ho)).status_code == 404


async def test_summary_sums_and_excludes_deleted(client, session):
    user, h, cat = await home(client, session)
    cats = (await client.get(f"{API}/expense-categories", headers=h)).json()
    c2 = cats[1]["id"]
    member, h2 = await second_member(client, session, h)
    await spend(client, h, cat, "a", amount=100_000)
    await spend(client, h, cat, "b", amount=50_000, paid_by_user_id=member.id)
    await spend(client, h, c2, "c", amount=7_000)
    gone = (await spend(client, h, c2, "d", amount=999_000)).json()
    await client.delete(f"{API}/expenses/{gone['id']}", headers=im(h, 1))
    await spend(client, h, cat, "e", amount=5, spent_on="2026-11-30")
    r = await client.get(f"{API}/expenses/summary?month=2026-12", headers=h)
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["total"] == 157_000 and isinstance(s["total"], int)
    by_cat = {c["category_id"]: c for c in s["by_category"]}
    assert by_cat[cat]["total"] == 150_000 and by_cat[c2]["total"] == 7_000 and by_cat[cat]["name"] == cats[0]["name"]
    by_payer = {p["user_id"]: p for p in s["by_payer"]}
    assert by_payer[user.id]["total"] == 107_000 and by_payer[member.id]["total"] == 50_000
    assert by_payer[member.id]["display_name"] == member.display_name
    # tháng trống
    e = (await client.get(f"{API}/expenses/summary?month=2025-01", headers=h)).json()
    assert e == {"total": 0, "by_category": [], "by_payer": []}
    # thành viên rời Nhà -> tên chung, user_id null, gộp lại
    assert (await client.post(f"{API}/households/me/leave", headers=h2)).status_code == 204
    s = (await client.get(f"{API}/expenses/summary?month=2026-12", headers=h)).json()
    left = [p for p in s["by_payer"] if p["user_id"] is None]
    assert len(left) == 1 and left[0]["display_name"] == "Thành viên đã rời" and left[0]["total"] == 50_000
    assert s["total"] == 157_000
    # tài khoản bị xoá hẳn (paid_by_user_id SET NULL) cũng gộp vào "đã rời"
    await session.execute(text("DELETE FROM users WHERE id = :i"), {"i": member.id})
    await session.commit()
    s = (await client.get(f"{API}/expenses/summary?month=2026-12", headers=h)).json()
    left = [p for p in s["by_payer"] if p["user_id"] is None]
    assert len(left) == 1 and left[0]["total"] == 50_000


async def test_month_boundary_uses_spent_on(client, session):
    _, h, cat = await home(client, session)
    await spend(client, h, cat, "a", amount=10, spent_on="2026-12-31")
    await spend(client, h, cat, "b", amount=20, spent_on="2027-01-01")
    await spend(client, h, cat, "c", amount=40, spent_on="2026-12-01")
    dec = (await client.get(f"{API}/expenses?month=2026-12", headers=h)).json()["items"]
    jan = (await client.get(f"{API}/expenses?month=2027-01", headers=h)).json()["items"]
    assert sorted(i["amount_vnd"] for i in dec) == [10, 40]
    assert [i["amount_vnd"] for i in jan] == [20]
    assert (await client.get(f"{API}/expenses/summary?month=2026-12", headers=h)).json()["total"] == 50
    assert (await client.get(f"{API}/expenses/summary?month=2027-01", headers=h)).json()["total"] == 20


@pytest.mark.parametrize("bad", ["2026-13", "2026-00", "2026-1", "202612", "abcd-ef", "2026-12-01", "0000-01"])
async def test_bad_month_and_params(client, session, bad):
    _, h, _ = await home(client, session)
    assert (await client.get(f"{API}/expenses?month={bad}", headers=h)).status_code == 422
    assert (await client.get(f"{API}/expenses/summary?month={bad}", headers=h)).status_code == 422


async def test_summary_requires_month(client, session):
    _, h, _ = await home(client, session)
    assert (await client.get(f"{API}/expenses/summary", headers=h)).status_code == 422


async def test_list_params(client, session):
    _, h, cat = await home(client, session)
    for bad in ("limit=0", "limit=101", "cursor=@@@", "cursor=" + base64.urlsafe_b64encode(b"x").decode()):
        assert (await client.get(f"{API}/expenses?{bad}", headers=h)).status_code == 422, bad
    await spend(client, h, cat, "a")
    c2 = (await client.get(f"{API}/expense-categories", headers=h)).json()[1]["id"]
    await spend(client, h, c2, "b")
    r = (await client.get(f"{API}/expenses?category_id={c2}", headers=h)).json()["items"]
    assert len(r) == 1 and r[0]["category_id"] == c2


async def test_pagination_stable(client, session):
    user, h, cat = await home(client, session)
    gid = (await session.execute(select(Membership.group_id).where(Membership.user_id == user.id))).scalar_one()
    base = date(2026, 12, 1)
    # nhiều khoản cùng ngày để thử khoá phụ theo id
    session.add_all(
        Expense(
            group_id=gid,
            amount_vnd=1000 + i,
            category_id=cat,
            spent_on=date.fromordinal(base.toordinal() + i % 7),
            paid_by_user_id=user.id,
            created_by=user.id,
            idempotency_key=f"seed-{i}",
            request_hash="0" * 64,
        )
        for i in range(250)
    )
    await session.commit()
    seen, cursor, pages = [], None, 0
    while True:
        url = f"{API}/expenses?limit=100" + (f"&cursor={cursor}" if cursor else "")
        r = await client.get(url, headers=h)
        assert r.status_code == 200, r.text
        j = r.json()
        seen += j["items"]
        pages += 1
        cursor = j["next_cursor"]
        if cursor is None:
            break
        assert pages < 10
    assert pages == 3
    ids = [i["id"] for i in seen]
    assert len(ids) == 250 and len(set(ids)) == 250
    keys = [(i["spent_on"], i["id"]) for i in seen]
    assert keys == sorted(keys, reverse=True)


async def test_pagination_stable_under_insert(client, session):
    _, h, cat = await home(client, session)
    for i in range(5):
        await spend(client, h, cat, f"k{i}", spent_on="2026-12-05")
    p1 = (await client.get(f"{API}/expenses?limit=2", headers=h)).json()
    await spend(client, h, cat, "new", spent_on="2026-12-30")  # mới hơn, nằm trước con trỏ
    p2 = (await client.get(f"{API}/expenses?limit=2&cursor={p1['next_cursor']}", headers=h)).json()
    assert not {i["id"] for i in p1["items"]} & {i["id"] for i in p2["items"]}


async def test_requires_household_and_auth(client, session):
    assert (await client.get(f"{API}/expenses")).status_code == 401
    user = await make_user(session)
    tok = await login(client, user.email)
    h = {"Authorization": f"Bearer {tok.access_token}"}
    assert (await client.get(f"{API}/expenses", headers=h)).status_code == 404
    assert (await client.get(f"{API}/expense-categories", headers=h)).status_code == 404


async def test_spent_on_bounded_to_supported_years(client, session):
    _, h, cat = await home(client, session)
    for i, bad in enumerate(("1899-12-31", "2201-01-01", "9999-12-31")):
        assert (await spend(client, h, cat, f"k{i}", spent_on=bad)).status_code == 422, bad
    r = await spend(client, h, cat, "ok")
    assert r.status_code == 201
    e = r.json()
    assert (await client.patch(f"{API}/expenses/{e['id']}", json={"spent_on": "0001-01-01"}, headers=im(h, 1))).status_code == 422


async def test_audit_keeps_ids_not_amounts(client, session):
    from app.models import AuditLog

    _, h, cat = await home(client, session)
    r = await spend(client, h, cat, "a1", amount=123_456)
    assert r.status_code == 201
    row = (await session.execute(select(AuditLog).where(AuditLog.action == "expense.create"))).scalar_one()
    assert row.target_id == r.json()["id"]
    assert "amount_vnd" not in row.data and "123456" not in str(row.data)
