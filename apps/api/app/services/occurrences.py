from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from app.core.timeutil import VN_TZ


@dataclass
class Occurrence:
    schedule_id: int
    person_id: int
    title: str
    location: str | None
    date: date  # ngày học theo giờ VN
    start: datetime  # UTC
    end: datetime  # UTC
    remind_minutes_before: int


def _utc(d: date, t: time) -> datetime:
    return datetime.combine(d, t, tzinfo=VN_TZ).astimezone(UTC)


def expand_occurrences(schedules: Iterable, exceptions: Iterable, start: date, end: date) -> list[Occurrence]:
    """Các buổi học thực tế trong [start, end] (ngày VN, gồm cả hai đầu), sắp theo giờ bắt đầu.

    Thuần tính toán, không đụng DB: nhận các đối tượng có thuộc tính như model Schedule / ScheduleException.
    """
    overrides = {(e.schedule_id, e.date): e for e in exceptions}
    out: list[Occurrence] = []
    for s in schedules:
        first = max(start, s.valid_from)
        last = end if s.valid_to is None else min(end, s.valid_to)
        d = first + timedelta(days=(s.weekday - first.isoweekday()) % 7)
        while d <= last:
            exc = overrides.get((s.id, d))
            if exc is None:
                st, en = s.start_time, s.end_time
            elif exc.kind == "move":
                st, en = exc.new_start, exc.new_end
            else:  # cancel
                st = en = None
            if st is not None and en is not None:
                out.append(
                    Occurrence(s.id, s.person_id, s.title, s.location, d, _utc(d, st), _utc(d, en), s.remind_minutes_before)
                )
            d += timedelta(days=7)
    out.sort(key=lambda o: (o.start, o.schedule_id))
    return out
