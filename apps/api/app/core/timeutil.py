from datetime import UTC, date, datetime, timedelta, timezone
from typing import Annotated

from pydantic import AfterValidator

VN_TZ = timezone(timedelta(hours=7), "Asia/Ho_Chi_Minh")


def now_utc() -> datetime:
    return datetime.now(UTC)


def to_vn(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(VN_TZ)


def vn_today(now: datetime | None = None) -> date:
    return to_vn(now or now_utc()).date()


# Ngày người dùng nhập (lịch học, khoản chi): ngoài khoảng này thì phép tính giờ có thể tràn (OverflowError).
DATE_YEAR_MIN, DATE_YEAR_MAX = 1900, 2200


def _supported_year(d: date) -> date:
    if not DATE_YEAR_MIN <= d.year <= DATE_YEAR_MAX:
        raise ValueError(f"Năm phải trong khoảng {DATE_YEAR_MIN}-{DATE_YEAR_MAX}")
    return d


BoundedDate = Annotated[date, AfterValidator(_supported_year)]
