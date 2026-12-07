import asyncio
import json
from datetime import timedelta
from pathlib import Path

from app.core.timeutil import vn_today
from app.services.lunar import lunar_to_solar
from tests.test_households import authed, create

VECTORS = json.loads(
    (Path(__file__).resolve().parents[3] / "packages" / "lunar" / "vectors.json").read_text(encoding="utf8")
)
SHORT = next(m for m in VECTORS["short_months"] if not m["leap"])  # tháng thường chỉ 29 ngày
NO_LEAP_YEAR = next(int(y) for y, m in VECTORS["leap"].items() if m is None and int(y) > 2000)
LEAP_YEAR, LEAP_MONTH = next((int(y), m) for y, m in VECTORS["leap"].items() if m is not None and int(y) > 2000)


async def home(client, session):
    user, h = await authed(client, session)
    assert (await create(client, h)).status_code == 201
    return user, h


async def add(client, h, name="An", **kw):
    r = await client.post("/api/v1/people", json={"full_name": name, **kw}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


async def rel(client, h, kind, a, b):
    return await client.post(
        "/api/v1/relationships", json={"kind": kind, "a_person_id": a, "b_person_id": b}, headers=h
    )


def code(r):
    return r.json()["error"]["code"]


def im(h, v):
    return {**h, "If-Match": str(v)}


async def test_crud_with_version(client, session):
    _, h = await home(client, session)
    p = await add(client, h, "Ông Nội", gender="male", notes="x")
    assert p["version"] == 1 and p["is_deceased"] is False
    pid = p["id"]
    r = await client.patch(f"/api/v1/people/{pid}", json={"full_name": "Ông Cả"}, headers=im(h, 1))
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 2 and r.json()["full_name"] == "Ông Cả" and r.json()["gender"] == "male"
    stale = await client.patch(f"/api/v1/people/{pid}", json={"notes": "y"}, headers=im(h, 1))
    assert stale.status_code == 409 and code(stale) == "version_conflict"
    got = await client.get(f"/api/v1/people/{pid}", headers=h)
    assert got.json()["version"] == 2 and got.json()["notes"] == "x"
    listing = await client.get("/api/v1/people", headers=h)
    assert [i["id"] for i in listing.json()["items"]] == [pid] and listing.json()["next_cursor"] is None
    bad = await client.delete(f"/api/v1/people/{pid}", headers=im(h, 1))
    assert bad.status_code == 409 and code(bad) == "version_conflict"
    ok = await client.delete(f"/api/v1/people/{pid}", headers=im(h, 2))
    assert ok.status_code == 204
    assert (await client.get(f"/api/v1/people/{pid}", headers=h)).status_code == 404
    gone = await client.patch(f"/api/v1/people/{pid}", json={"notes": "z"}, headers=im(h, 2))
    assert gone.status_code == 404


async def test_concurrent_patch_one_wins(client, session):
    _, h = await home(client, session)
    pid = (await add(client, h))["id"]
    rs = await asyncio.gather(
        *[client.patch(f"/api/v1/people/{pid}", json={"notes": str(i)}, headers=im(h, 1)) for i in range(4)]
    )
    assert sorted(r.status_code for r in rs) == [200, 409, 409, 409]
    assert (await client.get(f"/api/v1/people/{pid}", headers=h)).json()["version"] == 2


async def test_pagination(client, session):
    _, h = await home(client, session)
    ids = [(await add(client, h, f"P{i}"))["id"] for i in range(5)]
    r1 = (await client.get("/api/v1/people?limit=2", headers=h)).json()
    assert [i["id"] for i in r1["items"]] == ids[:2] and r1["next_cursor"] is not None
    r2 = (await client.get(f"/api/v1/people?limit=2&cursor={r1['next_cursor']}", headers=h)).json()
    assert [i["id"] for i in r2["items"]] == ids[2:4]
    r3 = (await client.get(f"/api/v1/people?limit=2&cursor={r2['next_cursor']}", headers=h)).json()
    assert [i["id"] for i in r3["items"]] == ids[4:] and r3["next_cursor"] is None
    assert (await client.get("/api/v1/people?limit=201", headers=h)).status_code == 422


async def test_patch_without_if_match_428(client, session):
    _, h = await home(client, session)
    p = await add(client, h)
    r = await client.patch(f"/api/v1/people/{p['id']}", json={"notes": "a"}, headers=h)
    assert r.status_code == 428 and code(r) == "if_match_required"
    r = await client.delete(f"/api/v1/people/{p['id']}", headers=h)
    assert r.status_code == 428
    for bad in ("abc", "1.5", "0", "99999999999999999999"):
        r = await client.patch(f"/api/v1/people/{p['id']}", json={"notes": "a"}, headers=im(h, bad))
        assert r.status_code == 400, bad


async def test_patch_rejects_null_or_blank_name(client, session):
    _, h = await home(client, session)
    p = await add(client, h)
    r = await client.patch(f"/api/v1/people/{p['id']}", json={"full_name": None}, headers=im(h, 1))
    assert r.status_code == 422
    r = await client.patch(f"/api/v1/people/{p['id']}", json={"full_name": "  "}, headers=im(h, 1))
    assert r.status_code == 422


async def test_death_date_validation(client, session):
    _, h = await home(client, session)
    d = {"is_deceased": True}
    y, m = SHORT["year"], SHORT["month"]

    async def post(**kw):
        return await client.post("/api/v1/people", json={"full_name": "A", **d, **kw}, headers=h)

    # tháng thiếu: ngày 30 -> 422, ngày 29 -> ok
    r = await post(death_lunar_day=30, death_lunar_month=m, death_lunar_year=y)
    assert r.status_code == 422 and code(r) == "invalid_death_date"
    assert (await post(death_lunar_day=29, death_lunar_month=m, death_lunar_year=y)).status_code == 201
    # tháng nhuận không có
    r = await post(death_lunar_day=5, death_lunar_month=3, death_is_leap_month=True, death_lunar_year=NO_LEAP_YEAR)
    assert r.status_code == 422 and code(r) == "invalid_death_date"
    wrong = LEAP_MONTH % 12 + 1
    r = await post(death_lunar_day=5, death_lunar_month=wrong, death_is_leap_month=True, death_lunar_year=LEAP_YEAR)
    assert r.status_code == 422
    r = await post(death_lunar_day=5, death_lunar_month=LEAP_MONTH, death_is_leap_month=True, death_lunar_year=LEAP_YEAR)
    assert r.status_code == 201
    # không biết năm: ngày 1-30, tháng 1-12
    assert (await post(death_lunar_day=30, death_lunar_month=2)).status_code == 201
    for day, month in ((31, 2), (0, 2), (5, 13), (5, 0)):
        assert (await post(death_lunar_day=day, death_lunar_month=month)).status_code == 422, (day, month)
    # chỉ có ngày mà thiếu tháng
    assert (await post(death_lunar_day=3)).status_code == 422
    # PATCH kiểm trên bản đã gộp
    p = await add(client, h, "D", **d, death_lunar_day=29, death_lunar_month=m, death_lunar_year=y)
    r = await client.patch(f"/api/v1/people/{p['id']}", json={"death_lunar_day": 30}, headers=im(h, 1))
    assert r.status_code == 422
    # có ngày mất mà chưa đánh dấu đã mất
    r = await client.post(
        "/api/v1/people", json={"full_name": "E", "death_lunar_day": 3, "death_lunar_month": 3}, headers=h
    )
    assert r.status_code == 422


async def test_death_solar_date_consistency(client, session):
    _, h = await home(client, session)
    solar = lunar_to_solar(10, 4, 2021)
    base = {"full_name": "A", "is_deceased": True, "death_solar_date": solar.isoformat()}
    ok = await client.post(
        "/api/v1/people",
        json={**base, "death_lunar_day": 10, "death_lunar_month": 4, "death_lunar_year": 2021},
        headers=h,
    )
    assert ok.status_code == 201
    bad = await client.post(
        "/api/v1/people",
        json={**base, "death_lunar_day": 11, "death_lunar_month": 4, "death_lunar_year": 2021},
        headers=h,
    )
    assert bad.status_code == 422 and code(bad) == "death_date_mismatch"
    only = await client.post("/api/v1/people", json=base, headers=h)
    assert only.status_code == 201
    j = only.json()
    assert (j["death_lunar_day"], j["death_lunar_month"], j["death_lunar_year"], j["death_is_leap_month"]) == (
        10,
        4,
        2021,
        False,
    )


async def test_parent_cycle_rejected(client, session):
    _, h = await home(client, session)
    a, b, c = [(await add(client, h, n))["id"] for n in "ABC"]
    assert (await rel(client, h, "parent_child", a, b)).status_code == 201
    assert (await rel(client, h, "parent_child", b, c)).status_code == 201
    r = await rel(client, h, "parent_child", c, a)
    assert r.status_code == 422 and code(r) == "relationship_cycle"
    assert (await rel(client, h, "parent_child", a, a)).status_code == 422
    dup = await rel(client, h, "parent_child", a, b)
    assert dup.status_code == 409 and code(dup) == "relationship_exists"


async def test_concurrent_inserts_cannot_make_cycle(client, session):
    _, h = await home(client, session)
    a, b = [(await add(client, h, n))["id"] for n in "AB"]
    rs = await asyncio.gather(rel(client, h, "parent_child", a, b), rel(client, h, "parent_child", b, a))
    assert sorted(r.status_code for r in rs) == [201, 422]


async def test_concurrent_third_parent(client, session):
    _, h = await home(client, session)
    kid, *ps = [(await add(client, h, n))["id"] for n in ("K", "P1", "P2", "P3")]
    rs = await asyncio.gather(*[rel(client, h, "parent_child", p, kid) for p in ps])
    assert sorted(r.status_code for r in rs) == [201, 201, 422]


async def test_max_two_parents(client, session):
    _, h = await home(client, session)
    kid, p1, p2, p3 = [(await add(client, h, n))["id"] for n in ("K", "P1", "P2", "P3")]
    assert (await rel(client, h, "parent_child", p1, kid)).status_code == 201
    assert (await rel(client, h, "parent_child", p2, kid)).status_code == 201
    r = await rel(client, h, "parent_child", p3, kid)
    assert r.status_code == 422 and code(r) == "too_many_parents"


async def test_spouse_normalized(client, session):
    _, h = await home(client, session)
    a, b = [(await add(client, h, n))["id"] for n in "AB"]
    r = await rel(client, h, "spouse", b, a)
    assert r.status_code == 201
    assert (r.json()["a_person_id"], r.json()["b_person_id"]) == (a, b)
    dup = await rel(client, h, "spouse", a, b)
    assert dup.status_code == 409 and code(dup) == "relationship_exists"
    assert (await rel(client, h, "sibling", a, b)).status_code == 422


async def test_relationship_cross_household_404(client, session):
    _, h1 = await home(client, session)
    _, h2 = await home(client, session)
    a = (await add(client, h1))["id"]
    other = (await add(client, h2))["id"]
    assert (await rel(client, h1, "parent_child", a, other)).status_code == 404
    assert (await client.get(f"/api/v1/people/{other}", headers=h1)).status_code == 404
    assert (await client.patch(f"/api/v1/people/{other}", json={"notes": "x"}, headers=im(h1, 1))).status_code == 404
    assert (await client.delete(f"/api/v1/people/{other}", headers=im(h1, 1))).status_code == 404
    other_b = (await add(client, h2, "Z"))["id"]
    rid = (await rel(client, h2, "spouse", other, other_b)).json()["id"]
    assert (await client.delete(f"/api/v1/relationships/{rid}", headers=h1)).status_code == 404


async def test_family_tree_and_delete_relationship(client, session):
    _, h = await home(client, session)
    a, b = [(await add(client, h, n))["id"] for n in "AB"]
    rid = (await rel(client, h, "parent_child", a, b)).json()["id"]
    t = (await client.get("/api/v1/family-tree", headers=h)).json()
    assert [p["id"] for p in t["people"]] == [a, b]
    assert [(r["kind"], r["a_person_id"], r["b_person_id"]) for r in t["relationships"]] == [("parent_child", a, b)]
    assert (await client.delete(f"/api/v1/relationships/{rid}", headers=h)).status_code == 204
    assert (await client.get("/api/v1/family-tree", headers=h)).json()["relationships"] == []
    # xoá người thì quan hệ đi theo
    await rel(client, h, "spouse", a, b)
    assert (await client.delete(f"/api/v1/people/{a}", headers=im(h, 1))).status_code == 204
    assert (await client.get("/api/v1/family-tree", headers=h)).json()["relationships"] == []


async def test_person_in_use_blocks_delete(client, session, monkeypatch):
    from app.api import people

    _, h = await home(client, session)
    p = await add(client, h)

    async def busy(session, person_id):
        return "person_has_schedules"

    monkeypatch.setattr(people, "person_in_use", busy)
    r = await client.delete(f"/api/v1/people/{p['id']}", headers=im(h, 1))
    assert r.status_code == 409 and code(r) == "person_has_schedules"
    monkeypatch.undo()
    assert (await client.delete(f"/api/v1/people/{p['id']}", headers=im(h, 1))).status_code == 204


async def test_requires_household_and_auth(client, session):
    assert (await client.get("/api/v1/people")).status_code == 401
    _, h = await authed(client, session)
    r = await client.get("/api/v1/people", headers=h)
    assert r.status_code == 404 and code(r) == "no_household"


async def test_oversize_id_is_422(client, session):
    _, h = await home(client, session)
    big = 2**63
    assert (await client.get(f"/api/v1/people/{big}", headers=h)).status_code == 422
    assert (await client.delete(f"/api/v1/relationships/{big}", headers=h)).status_code == 422
    assert (await client.delete(f"/api/v1/households/me/invites/{big}", headers=h)).status_code == 422
    assert (await client.delete(f"/api/v1/households/me/members/{big}", headers=h)).status_code == 422
    assert (await client.post(f"/api/v1/households/me/members/{big}/transfer-owner", headers=h)).status_code == 422
    assert (await client.get("/api/v1/people/0", headers=h)).status_code == 422


async def test_death_solar_date_with_lunar_day_month_keeps_year(client, session):
    _, h = await home(client, session)
    solar = lunar_to_solar(10, 4, 2021)
    r = await client.post(
        "/api/v1/people",
        json={"full_name": "A", "is_deceased": True, "death_solar_date": solar.isoformat(), "death_lunar_day": 10, "death_lunar_month": 4},
        headers=h,
    )
    assert r.status_code == 201, r.text
    assert r.json()["death_lunar_year"] == 2021


async def test_death_solar_date_in_future_rejected(client, session):
    _, h = await home(client, session)
    base = {"full_name": "A", "is_deceased": True}
    r = await client.post("/api/v1/people", json={**base, "death_solar_date": (vn_today() + timedelta(days=1)).isoformat()}, headers=h)
    assert r.status_code == 422 and code(r) == "invalid_death_date"
    assert (await client.post("/api/v1/people", json={**base, "death_solar_date": vn_today().isoformat()}, headers=h)).status_code == 201
