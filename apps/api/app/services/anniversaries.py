from datetime import date

from app.models import Person
from app.services.lunar import anniversary_date


def anniversary_of(p: Person, lunar_year: int) -> date | None:
    """Ngày dương của giỗ `p` trong năm âm `lunar_year`; None nếu chưa có giỗ (thiếu ngày/tháng mất,
    hoặc năm mất đã biết ≥ năm đó). Người gọi tự lọc is_deceased."""
    if p.death_lunar_day is None or p.death_lunar_month is None:
        return None
    if p.death_lunar_year is not None and p.death_lunar_year >= lunar_year:
        return None
    return anniversary_date(p.death_lunar_day, p.death_lunar_month, p.death_is_leap_month, lunar_year)
