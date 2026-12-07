import asyncio
import json
from datetime import UTC, date, datetime, time, timedelta

import httpx
import respx
from sqlalchemy import select, text

from app.core.db import SessionLocal
from app.models import DeviceToken, Group, Membership, Person, ReminderDelivery, ReminderPref, Schedule, ScheduleException
from app.notify import templates
from app.notify.push import EXPO_SEND, ExpoPushProvider, FakePushProvider, PushMessage
from app.services.lunar import anniversary_date
from app.services.reminders import run_reminders
from app.worker import run_once
from tests.factories import make_user

SUN_2315 = datetime(2026, 12, 13, 23, 15, tzinfo=UTC)  # = thứ Hai 14/12/2026 06:15 giờ VN
MONDAY = date(2026, 12, 14)


async def house(session, n_users=2, tokens=True):
    g = Group(name="Nhà")
    session.add(g)
    await session.flush()
    users = []
    for i in range(n_users):
        u = await make_user(session)
        session.add(Membership(group_id=g.id, user_id=u.id, role="owner" if i == 0 else "member"))
        if tokens:
            session.add(DeviceToken(user_id=u.id, platform="ios", expo_token=f"ExponentPushToken[u{u.id}]"))
        users.append(u)
    await session.commit()
    return g, users


async def person(session, g, name="Bé Na", **kw):
    p = Person(group_id=g.id, full_name=name, **kw)
    session.add(p)
    await session.commit()
    return p


async def sched(session, g, p, **kw):
    kw = {"title": "Toán", "location": "P.101", "weekday": 1, "start_time": time(6, 30), "end_time": time(7, 30),
          "valid_from": date(2026, 9, 1), "remind_minutes_before": 15, **kw}
    s = Schedule(group_id=g.id, person_id=p.id, **kw)
    session.add(s)
    await session.commit()
    return s


async def test_class_reminder_vn_midnight_boundary(session):
    g, (a, b) = await house(session)
    p = await person(session, g)
    await sched(session, g, p)  # thứ Hai 06:30 VN, nhắc 15 phút
    push = FakePushProvider()
    assert await run_reminders(session, push, SUN_2315 - timedelta(minutes=1)) == 0
    assert push.sent == []
    assert await run_reminders(session, push, SUN_2315) == 2  # cả hai thành viên
    assert sorted(m.to for m in push.sent) == sorted([f"ExponentPushToken[u{a.id}]", f"ExponentPushToken[u{b.id}]"])
    m = push.sent[0]
    assert m.title == "Bé Na: Toán lúc 06:30" and m.body == "Còn 15 phút · P.101"
    assert m.data["kind"] == "class" and m.data["person_id"] == p.id
    assert await run_reminders(session, push, SUN_2315 + timedelta(minutes=1)) == 0  # không gửi lại
    d = (await session.execute(select(ReminderDelivery))).scalars().first()
    assert (d.kind, d.occurs_on, d.milestone) == ("class", MONDAY, "class")


async def test_class_reminder_for_late_utc_evening_class(session):
    """Tiết 01:00 VN thứ Ba = 18:00 UTC thứ Hai: ngày VN khác ngày UTC."""
    g, _ = await house(session)
    p = await person(session, g)
    await sched(session, g, p, weekday=2, start_time=time(1, 0), end_time=time(2, 0))
    push = FakePushProvider()
    now = datetime(2026, 12, 14, 17, 45, tzinfo=UTC)  # thứ Ba 00:45 VN
    assert await run_reminders(session, push, now) == 2
    assert push.sent[0].title == "Bé Na: Toán lúc 01:00"


async def test_no_late_class_reminder(session):
    g, _ = await house(session)
    p = await person(session, g)
    await sched(session, g, p)
    push = FakePushProvider()
    start = datetime(2026, 12, 13, 23, 30, tzinfo=UTC)
    assert await run_reminders(session, push, start) == 0
    assert await run_reminders(session, push, start + timedelta(minutes=10)) == 0
    assert push.sent == []


async def test_zero_minutes_means_no_reminder(session):
    g, _ = await house(session)
    p = await person(session, g)
    await sched(session, g, p, remind_minutes_before=0)
    push = FakePushProvider()
    assert await run_reminders(session, push, datetime(2026, 12, 13, 23, 29, tzinfo=UTC)) == 0


async def test_cancelled_occurrence_not_reminded_and_moved_uses_new_time(session):
    g, _ = await house(session)
    p = await person(session, g)
    s = await sched(session, g, p)
    session.add(ScheduleException(schedule_id=s.id, date=MONDAY, kind="cancel"))
    await session.commit()
    push = FakePushProvider()
    assert await run_reminders(session, push, SUN_2315) == 0
    exc = (await session.execute(select(ScheduleException))).scalar_one()
    exc.kind, exc.new_start, exc.new_end = "move", time(8, 0), time(9, 0)
    await session.commit()
    assert await run_reminders(session, push, SUN_2315) == 0  # giờ cũ: không còn nhắc
    assert await run_reminders(session, push, datetime(2026, 12, 14, 0, 45, tzinfo=UTC)) == 2  # 07:45 VN
    assert push.sent[0].title == "Bé Na: Toán lúc 08:00"


async def test_pref_opt_out_per_child(session):
    g, (dad, mom) = await house(session)
    a = await person(session, g, "Bé A")
    b = await person(session, g, "Bé B")
    await sched(session, g, a)
    await sched(session, g, b, title="Văn")
    session.add(ReminderPref(user_id=mom.id, group_id=g.id, kind="class", person_id=b.id, enabled=False))
    await session.commit()
    push = FakePushProvider()
    assert await run_reminders(session, push, SUN_2315) == 3
    got = sorted((m.to, m.title) for m in push.sent)
    dad_t, mom_t = f"ExponentPushToken[u{dad.id}]", f"ExponentPushToken[u{mom.id}]"
    assert got == sorted([(dad_t, "Bé A: Toán lúc 06:30"), (dad_t, "Bé B: Văn lúc 06:30"), (mom_t, "Bé A: Toán lúc 06:30")])


async def test_pref_precedence_specific_beats_kindwide(session):
    g, (dad, mom) = await house(session)
    a = await person(session, g, "Bé A")
    b = await person(session, g, "Bé B")
    await sched(session, g, a)
    await sched(session, g, b, title="Văn")
    # mẹ tắt chung cho lịch học nhưng bật riêng bé A; bố tắt riêng bé A
    session.add_all([
        ReminderPref(user_id=mom.id, group_id=g.id, kind="class", person_id=None, enabled=False),
        ReminderPref(user_id=mom.id, group_id=g.id, kind="class", person_id=a.id, enabled=True),
        ReminderPref(user_id=dad.id, group_id=g.id, kind="class", person_id=a.id, enabled=False),
    ])
    await session.commit()
    push = FakePushProvider()
    await run_reminders(session, push, SUN_2315)
    got = sorted((m.to, m.title) for m in push.sent)
    assert got == sorted([(f"ExponentPushToken[u{mom.id}]", "Bé A: Toán lúc 06:30"), (f"ExponentPushToken[u{dad.id}]", "Bé B: Văn lúc 06:30")])


async def test_user_without_devices_gets_no_delivery_row(session):
    g, (a, b) = await house(session)
    await session.execute(text("DELETE FROM device_tokens WHERE user_id = :i"), {"i": b.id})
    await session.commit()
    p = await person(session, g)
    await sched(session, g, p)
    push = FakePushProvider()
    assert await run_reminders(session, push, SUN_2315) == 1
    rows = (await session.execute(select(ReminderDelivery))).scalars().all()
    assert [r.user_id for r in rows] == [a.id]
    # b đăng ký thiết bị sau đó, vẫn nhận được nhắc nếu còn trong khung giờ
    session.add(DeviceToken(user_id=b.id, platform="ios", expo_token="ExponentPushToken[late]"))
    await session.commit()
    assert await run_reminders(session, push, SUN_2315 + timedelta(minutes=5)) == 1


async def test_other_household_not_notified(session):
    g, _ = await house(session)
    g2, (x,) = await house(session, n_users=1)
    p = await person(session, g)
    await sched(session, g, p)
    push = FakePushProvider()
    assert await run_reminders(session, push, SUN_2315) == 2
    assert all(f"u{x.id}]" not in m.to for m in push.sent)


async def _deceased(session, g, **kw):
    return await person(session, g, "Ông Nội", is_deceased=True, death_lunar_day=10, death_lunar_month=4,
                        death_lunar_year=2000, **kw)


async def test_anniversary_milestones_and_window(session):
    g, (a, b) = await house(session)
    p = await _deceased(session, g)
    d = anniversary_date(10, 4, False, 2027)
    push = FakePushProvider()
    day7 = d - timedelta(days=7)
    def at(day, h, m):  # giờ VN -> UTC
        return (datetime.combine(day, time(h, m)) - timedelta(hours=7)).replace(tzinfo=UTC)

    assert await run_reminders(session, push, at(day7, 7, 59)) == 0  # 07:59 VN chưa gửi
    assert await run_reminders(session, push, at(day7, 8, 0)) == 2  # 08:00 VN = 01:00 UTC
    assert push.sent[0].title == "Giỗ Ông Nội"
    assert push.sent[0].body == f"Còn 7 ngày · 10/04 âm lịch ({d:%d/%m/%Y})"
    assert push.sent[0].data["kind"] == "anniversary" and push.sent[0].data["person_id"] == p.id
    assert await run_reminders(session, push, at(day7, 8, 1)) == 0  # không gửi lại
    assert await run_reminders(session, push, at(day7, 21, 0)) == 0
    assert await run_reminders(session, push, at(d - timedelta(days=3), 9, 0)) == 0
    assert await run_reminders(session, push, at(d - timedelta(days=1), 20, 59)) == 2
    assert push.sent[-1].body.startswith("Ngày mai · ")
    assert await run_reminders(session, push, at(d, 21, 0)) == 0  # sau 21:00 VN: bỏ qua
    assert await run_reminders(session, push, at(d, 8, 30)) == 2
    assert push.sent[-1].body.startswith("Hôm nay · ")
    ms = sorted(r.milestone for r in (await session.execute(select(ReminderDelivery).where(ReminderDelivery.user_id == a.id))).scalars())
    assert ms == ["d0", "d1", "d7"]


async def test_anniversary_across_new_year_and_tet(session):
    """Ngày 20/01/2027 (VN) còn 7 ngày tới mùng 1 Tết 2027 (năm âm hiện tại vẫn là 2026)."""
    g, _ = await house(session)
    await person(session, g, "Cụ", is_deceased=True, death_lunar_day=1, death_lunar_month=1, death_lunar_year=1990)
    tet = anniversary_date(1, 1, False, 2027)
    push = FakePushProvider()
    now = datetime.combine(tet - timedelta(days=7), time(2, 0), tzinfo=UTC)
    assert await run_reminders(session, push, now) == 2


async def test_anniversary_skips_death_year_and_living_and_prefs(session):
    g, (a, b) = await house(session)
    d = anniversary_date(10, 4, False, 2027)
    await person(session, g, "Mới mất", is_deceased=True, death_lunar_day=10, death_lunar_month=4, death_lunar_year=2027)
    await person(session, g, "Còn sống", death_lunar_day=10, death_lunar_month=4)
    p = await _deceased(session, g)
    session.add(ReminderPref(user_id=b.id, group_id=g.id, kind="anniversary", person_id=None, enabled=False))
    await session.commit()
    push = FakePushProvider()
    now = datetime.combine(d, time(2, 0), tzinfo=UTC)
    assert await run_reminders(session, push, now) == 1
    assert push.sent[0].to == f"ExponentPushToken[u{a.id}]" and push.sent[0].data["person_id"] == p.id


async def test_run_twice_concurrently_no_duplicates(session):
    g, users = await house(session, n_users=5)
    for i in range(3):
        p = await person(session, g, f"Bé {i}")
        await sched(session, g, p)
    push = FakePushProvider()

    async def one():
        async with SessionLocal() as s:
            return await run_reminders(s, push, SUN_2315)

    results = await asyncio.gather(*(one() for _ in range(4)))
    assert sum(results) == 15 and len(push.sent) == 15
    assert len({(m.to, m.title) for m in push.sent}) == 15
    n = (await session.execute(text("SELECT count(*) FROM reminder_deliveries"))).scalar_one()
    assert n == 15


async def test_device_not_registered_deletes_token(session):
    g, (a, b) = await house(session)
    p = await person(session, g)
    await sched(session, g, p)
    push = FakePushProvider()
    a_id, b_id = a.id, b.id
    push.dead_tokens.add(f"ExponentPushToken[u{a_id}]")
    assert await run_reminders(session, push, SUN_2315) == 1  # chỉ b nhận được
    session.expire_all()
    left = (await session.execute(select(DeviceToken.user_id))).scalars().all()
    assert left == [b_id]


async def test_expo_provider_batches_and_reports_tickets():
    msgs = [PushMessage(to=f"ExponentPushToken[{i}]", title="t", body="b", data={"k": i}) for i in range(250)]
    with respx.mock(assert_all_called=True) as mock:
        def reply(request: httpx.Request) -> httpx.Response:
            sent = json.loads(request.content)
            assert len(sent) <= 100 and request.headers["authorization"] == "Bearer SECRET"
            data = [
                {"status": "error", "message": "x", "details": {"error": "DeviceNotRegistered"}} if m["to"].endswith("[7]")
                else {"status": "ok", "id": "tk"}
                for m in sent
            ]
            return httpx.Response(200, json={"data": data})

        route = mock.post(EXPO_SEND).mock(side_effect=reply)
        res = await ExpoPushProvider("SECRET").send(msgs)
    assert route.call_count == 3 and len(res) == 250
    assert [r.error for r in res if not r.ok] == ["DeviceNotRegistered"] and res[7].error == "DeviceNotRegistered"


async def test_expo_provider_transport_error_marks_failed():
    with respx.mock() as mock:
        mock.post(EXPO_SEND).mock(return_value=httpx.Response(500, text="boom"))
        res = await ExpoPushProvider().send([PushMessage(to="ExponentPushToken[a]", title="t", body="b", data={})])
    assert len(res) == 1 and not res[0].ok and res[0].error


async def test_expo_end_to_end_deletes_dead_token(session):
    g, (a, b) = await house(session)
    p = await person(session, g)
    await sched(session, g, p)
    a_id, b_id = a.id, b.id
    with respx.mock() as mock:
        def reply(request):
            sent = json.loads(request.content)
            return httpx.Response(200, json={"data": [
                {"status": "error", "details": {"error": "DeviceNotRegistered"}} if m["to"].endswith(f"u{a_id}]") else {"status": "ok", "id": "x"}
                for m in sent
            ]})
        mock.post(EXPO_SEND).mock(side_effect=reply)
        assert await run_reminders(session, ExpoPushProvider(), SUN_2315) == 1
    session.expire_all()
    assert (await session.execute(select(DeviceToken.user_id))).scalars().all() == [b_id]


def test_templates():
    assert templates.class_reminder("Na", "Toán", time(6, 5), 15, "P.1") == ("Na: Toán lúc 06:05", "Còn 15 phút · P.1")
    assert templates.class_reminder("Na", "Toán", time(6, 5), 3, None) == ("Na: Toán lúc 06:05", "Còn 3 phút")
    assert templates.anniversary_reminder("Ông", 1, 3, 2, date(2027, 3, 9)) == ("Giỗ Ông", "Ngày mai · 03/02 âm lịch (09/03/2027)")


async def test_run_once_runs_jobs_independently(session):
    from app.worker import run_once

    g, _ = await house(session)
    p = await person(session, g)
    await sched(session, g, p)
    push = FakePushProvider()
    out = await run_once(SUN_2315, push=push)
    assert out["reminders"] == 2 and "emails" in out and len(push.sent) == 2


async def test_run_once_isolates_failing_job(monkeypatch, caplog):
    import app.worker as worker

    async def boom(*a, **k):
        raise RuntimeError("hỏng")

    monkeypatch.setattr(worker, "send_due_emails", boom)
    out = await run_once(SUN_2315, push=FakePushProvider())
    assert out == {"emails": None, "reminders": 0, "live_activities": 0, "purge": 0}
    assert any('"job": "send_due_emails"' in r.getMessage() and '"ok": false' in r.getMessage() for r in caplog.records)


async def test_main_drains_emails_while_slow_jobs_run(monkeypatch):
    """Email chạy nhịp ngắn riêng: vẫn gửi được trong lúc vòng nhắc/Live Activity đang chạy dở."""
    import app.worker as worker

    emails, jobs = [], []
    three_email_ticks = asyncio.Event()

    async def fake_emails(*a, **k):
        emails.append(1)
        if len(emails) == 3:
            three_email_ticks.set()
        return 0

    async def slow_jobs(*a, **k):
        jobs.append(1)
        await three_email_ticks.wait()  # chạy tuần tự (email chờ vòng chậm) thì kẹt ở đây
        return {}

    monkeypatch.setattr(worker, "run_emails", fake_emails)
    monkeypatch.setattr(worker, "run_jobs", slow_jobs)
    await asyncio.wait_for(worker.main(max_loops=3, interval=0, email_interval=0), timeout=5)
    assert len(emails) == 3 and len(jobs) == 3
    assert worker.EMAIL_INTERVAL_SECONDS == 5 and worker.INTERVAL_SECONDS == 60


def test_worker_entry_configures_logging(monkeypatch):
    import app.worker as worker

    seen = []

    async def fake_main(*a, **k):
        seen.append("main")

    monkeypatch.setattr(worker, "configure_logging", lambda env: seen.append(env))
    monkeypatch.setattr(worker, "main", fake_main)
    worker.run()
    assert seen == [worker.settings.env, "main"]


async def test_inactive_user_gets_no_reminder(session):
    from sqlalchemy import update

    from app.models import User

    g, (a, b) = await house(session)
    p = await person(session, g)
    await sched(session, g, p)
    await session.execute(update(User).where(User.id == b.id).values(is_active=False))
    await session.commit()
    push = FakePushProvider()
    assert await run_reminders(session, push, SUN_2315) == 1
    assert [m.to for m in push.sent] == [f"ExponentPushToken[u{a.id}]"]
