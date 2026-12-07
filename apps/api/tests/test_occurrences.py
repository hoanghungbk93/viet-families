from datetime import UTC, date, datetime, time
from types import SimpleNamespace

from app.services.occurrences import expand_occurrences


def sched(**kw):
    base = dict(
        id=1, person_id=9, title="Toán", location="P.101", weekday=1,  # thứ Hai
        start_time=time(14, 0), end_time=time(15, 0),
        valid_from=date(2026, 1, 1), valid_to=None, remind_minutes_before=15,
    )
    return SimpleNamespace(**(base | kw))


def exc(**kw):
    return SimpleNamespace(**({"schedule_id": 1, "kind": "cancel", "new_start": None, "new_end": None} | kw))


CANCEL_14 = exc(date=date(2026, 12, 14))
MOVE_21 = exc(date=date(2026, 12, 21), kind="move", new_start=time(16, 0), new_end=time(17, 0))


def test_expand_weekly_with_cancel_and_move():
    # 2026-12-07 là thứ Hai: các thứ Hai trong 07..27 là 07, 14, 21; huỷ 14 nên còn 2 buổi.
    out = expand_occurrences([sched()], [CANCEL_14, MOVE_21], date(2026, 12, 7), date(2026, 12, 27))
    assert [o.date for o in out] == [date(2026, 12, 7), date(2026, 12, 21)]
    assert out[0].start == datetime(2026, 12, 7, 7, 0, tzinfo=UTC)  # 14:00 VN = 07:00 UTC
    assert out[0].end == datetime(2026, 12, 7, 8, 0, tzinfo=UTC)
    assert out[1].start == datetime(2026, 12, 21, 9, 0, tzinfo=UTC)  # dời sang 16:00 VN = 09:00 UTC
    assert out[1].end == datetime(2026, 12, 21, 10, 0, tzinfo=UTC)
    assert out[0].start.utcoffset().total_seconds() == 0
    assert (out[0].schedule_id, out[0].person_id, out[0].title, out[0].location, out[0].remind_minutes_before) == (
        1, 9, "Toán", "P.101", 15,
    )
    # kéo dài khoảng tới 28/12 thì ra đủ 3 buổi
    assert len(expand_occurrences([sched()], [CANCEL_14, MOVE_21], date(2026, 12, 7), date(2026, 12, 28))) == 3


def test_expand_respects_valid_range():
    s = sched(valid_from=date(2026, 12, 10), valid_to=date(2026, 12, 21))
    out = expand_occurrences([s], [], date(2026, 12, 1), date(2026, 12, 31))
    assert [o.date for o in out] == [date(2026, 12, 14), date(2026, 12, 21)]  # cả hai đầu đều tính
    assert expand_occurrences([s], [], date(2026, 12, 22), date(2026, 12, 31)) == []


def test_expand_vn_day_boundary_and_sorted():
    early = sched(id=2, start_time=time(6, 30), end_time=time(7, 30))
    out = expand_occurrences([sched(), early], [], date(2026, 12, 7), date(2026, 12, 7))
    # 06:30 VN thứ Hai = 23:30 UTC Chủ nhật; vẫn thuộc ngày VN 07/12 và đứng trước tiết 14:00
    assert [o.schedule_id for o in out] == [2, 1]
    assert out[0].date == date(2026, 12, 7)
    assert out[0].start == datetime(2026, 12, 6, 23, 30, tzinfo=UTC)


def test_expand_ignores_exception_of_other_schedule_and_empty_range():
    other = exc(schedule_id=2, date=date(2026, 12, 7))
    assert len(expand_occurrences([sched()], [other], date(2026, 12, 7), date(2026, 12, 7))) == 1
    assert expand_occurrences([sched()], [], date(2026, 12, 8), date(2026, 12, 13)) == []
