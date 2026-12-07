from sqlalchemy import select

from app.models import Schedule
from tests.test_households import authed, create
from tests.test_people import add, code, home, im

URL = "/api/v1/schedules"


def body(person_id, **kw):
    return {
        "person_id": person_id, "title": "Toán", "location": "P.101", "weekday": 1,
        "start_time": "14:00", "end_time": "15:00", "valid_from": "2026-09-01", **kw,
    }


async def mk(client, h, pid, **kw):
    r = await client.post(URL, json=body(pid, **kw), headers=h)
    assert r.status_code == 201, r.text
    return r.json()


async def test_crud_with_version(client, session):
    _, h = await home(client, session)
    pid = (await add(client, h, "Bé Na"))["id"]
    s = await mk(client, h, pid)
    assert s["version"] == 1 and s["remind_minutes_before"] == 15 and s["valid_to"] is None
    assert s["start_time"] == "14:00:00" and s["exceptions"] == []
    r = await client.patch(f"{URL}/{s['id']}", json={"title": "Văn", "valid_to": "2026-12-31"}, headers=im(h, 1))
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 2 and r.json()["title"] == "Văn" and r.json()["location"] == "P.101"
    stale = await client.patch(f"{URL}/{s['id']}", json={"title": "x"}, headers=im(h, 1))
    assert stale.status_code == 409 and code(stale) == "version_conflict"
    assert (await client.patch(f"{URL}/{s['id']}", json={"title": "x"}, headers=h)).status_code == 428
    # PATCH làm hỏng khoảng giờ -> 422
    bad = await client.patch(f"{URL}/{s['id']}", json={"end_time": "13:00"}, headers=im(h, 2))
    assert bad.status_code == 422
    listing = await client.get(URL, headers=h)
    assert [i["id"] for i in listing.json()] == [s["id"]]
    assert (await client.get(f"{URL}?person_id={pid}", headers=h)).json()[0]["id"] == s["id"]
    assert (await client.get(f"{URL}/{s['id']}", headers=h)).json()["title"] == "Văn"
    assert (await client.delete(f"{URL}/{s['id']}", headers=im(h, 1))).status_code == 409
    assert (await client.delete(f"{URL}/{s['id']}", headers=im(h, 2))).status_code == 204
    assert (await client.get(f"{URL}/{s['id']}", headers=h)).status_code == 404


async def test_validation(client, session):
    _, h = await home(client, session)
    _, h2 = await authed(client, session)
    assert (await create(client, h2, "Nhà khác")).status_code == 201
    other = (await add(client, h2, "Người lạ"))["id"]
    pid = (await add(client, h))["id"]
    for kw in (
        {"end_time": "14:00"}, {"end_time": "13:00"}, {"weekday": 8}, {"weekday": 0},
        {"valid_to": "2026-08-31"}, {"remind_minutes_before": 241}, {"remind_minutes_before": -1},
        {"title": "  "}, {"start_time": "14:00+07:00"},
    ):
        r = await client.post(URL, json=body(pid, **kw), headers=h)
        assert r.status_code == 422, (kw, r.text)
    r = await client.post(URL, json=body(other), headers=h)
    assert r.status_code == 404 and code(r) == "not_found"
    assert (await client.post(URL, json=body(pid, remind_minutes_before=0, valid_to="2026-09-01"), headers=h)).status_code == 201


async def test_other_household_is_404(client, session):
    _, h = await home(client, session)
    _, h2 = await authed(client, session)
    assert (await create(client, h2, "Nhà khác")).status_code == 201
    s = await mk(client, h, (await add(client, h))["id"])
    e = await client.post(f"{URL}/{s['id']}/exceptions", json={"date": "2026-12-14", "kind": "cancel"}, headers=h)
    assert e.status_code == 201
    sid, eid = s["id"], e.json()["id"]
    assert (await client.get(f"{URL}/{sid}", headers=h2)).status_code == 404
    assert (await client.patch(f"{URL}/{sid}", json={"title": "x"}, headers=im(h2, 1))).status_code == 404
    assert (await client.delete(f"{URL}/{sid}", headers=im(h2, 1))).status_code == 404
    assert (await client.post(f"{URL}/{sid}/exceptions", json={"date": "2026-12-21", "kind": "cancel"}, headers=h2)).status_code == 404
    assert (await client.delete(f"{URL}/{sid}/exceptions/{eid}", headers=h2)).status_code == 404
    assert (await client.get(URL, headers=h2)).json() == []
    occ = await client.get("/api/v1/occurrences?from=2026-12-01&to=2026-12-31", headers=h2)
    assert occ.status_code == 200 and occ.json() == []
    # person_id của Nhà khác trong bộ lọc: không rò dữ liệu
    assert (await client.get(f"{URL}?person_id={s['person_id']}", headers=h2)).json() == []
    assert (await client.get(f"{URL}/{sid}", headers=h)).json()["exceptions"][0]["id"] == eid


async def test_exceptions(client, session):
    _, h = await home(client, session)
    s = await mk(client, h, (await add(client, h))["id"], valid_to="2026-12-31")
    u = f"{URL}/{s['id']}/exceptions"
    wrong = await client.post(u, json={"date": "2026-12-15", "kind": "cancel"}, headers=h)  # thứ Ba
    assert wrong.status_code == 422 and code(wrong) == "exception_wrong_weekday"
    for d in ("2026-08-31", "2027-01-04"):  # thứ Hai nhưng ngoài khoảng hiệu lực
        r = await client.post(u, json={"date": d, "kind": "cancel"}, headers=h)
        assert r.status_code == 422 and code(r) == "exception_out_of_range", d
    bad = (
        {"date": "2026-12-14", "kind": "cancel", "new_start": "16:00", "new_end": "17:00"},
        {"date": "2026-12-14", "kind": "cancel", "new_start": "16:00"},
        {"date": "2026-12-14", "kind": "move"},
        {"date": "2026-12-14", "kind": "move", "new_start": "16:00"},
        {"date": "2026-12-14", "kind": "move", "new_start": "17:00", "new_end": "16:00"},
        {"date": "2026-12-14", "kind": "move", "new_start": "16:00", "new_end": "16:00"},
        {"date": "2026-12-14", "kind": "skip"},
    )
    for b in bad:
        assert (await client.post(u, json=b, headers=h)).status_code == 422, b
    ok = await client.post(u, json={"date": "2026-12-14", "kind": "move", "new_start": "16:00", "new_end": "17:00"}, headers=h)
    assert ok.status_code == 201 and ok.json()["new_start"] == "16:00:00"
    dup = await client.post(u, json={"date": "2026-12-14", "kind": "cancel"}, headers=h)
    assert dup.status_code == 409 and code(dup) == "exception_exists"
    assert (await client.delete(f"{u}/{ok.json()['id']}", headers=h)).status_code == 204
    assert (await client.delete(f"{u}/{ok.json()['id']}", headers=h)).status_code == 404
    # exception của lịch khác không xoá được qua lịch này
    s2 = await mk(client, h, s["person_id"])
    e2 = await client.post(f"{URL}/{s2['id']}/exceptions", json={"date": "2026-12-14", "kind": "cancel"}, headers=h)
    assert (await client.delete(f"{u}/{e2.json()['id']}", headers=h)).status_code == 404
    # xoá lịch thì exception đi theo
    assert (await client.delete(f"{URL}/{s2['id']}", headers=im(h, 1))).status_code == 204


async def test_delete_person_with_schedules_409(client, session):
    _, h = await home(client, session)
    pid = (await add(client, h))["id"]
    s = await mk(client, h, pid)
    r = await client.delete(f"/api/v1/people/{pid}", headers=im(h, 1))
    assert r.status_code == 409 and code(r) == "person_has_schedules"
    assert (await client.get(f"{URL}/{s['id']}", headers=h)).status_code == 200  # lịch học còn nguyên
    assert (await client.delete(f"{URL}/{s['id']}", headers=im(h, 1))).status_code == 204
    assert (await client.delete(f"/api/v1/people/{pid}", headers=im(h, 1))).status_code == 204


async def test_delete_person_fk_race_maps_to_409(client, session, monkeypatch):
    """Lịch được tạo sau lúc kiểm: FK ON DELETE RESTRICT vẫn chặn và trả 409 person_has_schedules."""
    from app.api import people

    _, h = await home(client, session)
    pid = (await add(client, h))["id"]
    await mk(client, h, pid)

    async def blind(session, person_id):
        return None

    monkeypatch.setattr(people, "person_in_use", blind)
    r = await client.delete(f"/api/v1/people/{pid}", headers=im(h, 1))
    assert r.status_code == 409 and code(r) == "person_has_schedules"
    assert (await client.get(f"/api/v1/people/{pid}", headers=h)).status_code == 200
    assert len((await session.execute(select(Schedule))).scalars().all()) == 1


async def test_occurrences_endpoint(client, session):
    _, h = await home(client, session)
    pid = (await add(client, h))["id"]
    pid2 = (await add(client, h, "Bé Bo"))["id"]
    s = await mk(client, h, pid)
    await mk(client, h, pid2, weekday=2, title="Anh")
    base = f"{URL}/{s['id']}/exceptions"
    await client.post(base, json={"date": "2026-12-14", "kind": "cancel"}, headers=h)
    await client.post(base, json={"date": "2026-12-21", "kind": "move", "new_start": "16:00", "new_end": "17:00"}, headers=h)
    r = await client.get("/api/v1/occurrences?from=2026-12-07&to=2026-12-27", headers=h)
    assert r.status_code == 200, r.text
    got = [(o["date"], o["title"]) for o in r.json()]
    assert sorted(got) == sorted([("2026-12-07", "Toán"), ("2026-12-08", "Anh"), ("2026-12-15", "Anh"), ("2026-12-21", "Toán"), ("2026-12-22", "Anh")])
    starts = [o["start"] for o in r.json()]
    assert starts == sorted(starts)
    move = next(o for o in r.json() if o["date"] == "2026-12-21")
    assert move["start"].startswith("2026-12-21T09:00:00") and move["start"].endswith(("Z", "+00:00"))
    assert {"schedule_id", "person_id", "location", "end", "remind_minutes_before"} <= set(move)
    only = await client.get(f"/api/v1/occurrences?from=2026-12-07&to=2026-12-27&person_id={pid2}", headers=h)
    assert {o["title"] for o in only.json()} == {"Anh"}


async def test_occurrences_range_limit_422(client, session):
    _, h = await home(client, session)
    ok = await client.get("/api/v1/occurrences?from=2026-12-01&to=2027-01-31", headers=h)  # 62 ngày gồm cả hai đầu
    assert ok.status_code == 200
    for q in ("from=2026-12-01&to=2027-02-01", "from=2026-12-10&to=2026-12-09", "from=x&to=2026-12-09", "to=2026-12-09"):
        r = await client.get(f"/api/v1/occurrences?{q}", headers=h)
        assert r.status_code == 422, q


async def test_dates_bounded_to_supported_years(client, session):
    _, h = await home(client, session)
    pid = (await add(client, h, "Bé Na"))["id"]
    for bad in ({"valid_from": "1899-12-25"}, {"valid_from": "2201-01-05"}, {"valid_to": "9999-12-31"}):
        assert (await client.post(URL, json=body(pid, **bad), headers=h)).status_code == 422, bad
    s = await mk(client, h, pid, valid_from="2026-09-07")
    assert (await client.patch(f"{URL}/{s['id']}", json={"valid_to": "9999-12-31"}, headers=im(h, 1))).status_code == 422
    r = await client.post(f"{URL}/{s['id']}/exceptions", json={"date": "2201-01-06", "kind": "cancel"}, headers=h)
    assert r.status_code == 422
    for q in ("from=9999-12-25&to=9999-12-31", "from=0001-01-01&to=0001-01-31", "from=2200-12-01&to=2201-01-31"):
        assert (await client.get(f"/api/v1/occurrences?{q}", headers=h)).status_code == 422, q
    assert (await client.get("/api/v1/occurrences?from=2200-12-01&to=2200-12-31", headers=h)).status_code == 200


async def test_exception_audit_keeps_id_not_date(client, session):
    from app.models import AuditLog

    _, h = await home(client, session)
    pid = (await add(client, h, "Bé Na"))["id"]
    s = await mk(client, h, pid, valid_from="2026-09-07")
    e = await client.post(f"{URL}/{s['id']}/exceptions", json={"date": "2026-09-14", "kind": "cancel"}, headers=h)
    assert e.status_code == 201
    row = (await session.execute(select(AuditLog).where(AuditLog.action == "schedule_exception.create"))).scalar_one()
    assert row.data == {"exception_id": e.json()["id"]}
