from datetime import UTC, date, datetime, timedelta, timezone

VN_TZ = timezone(timedelta(hours=7), "Asia/Ho_Chi_Minh")


def now_utc() -> datetime:
    return datetime.now(UTC)


def to_vn(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(VN_TZ)


def vn_today(now: datetime | None = None) -> date:
    return to_vn(now or now_utc()).date()
