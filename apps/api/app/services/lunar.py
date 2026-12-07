"""Âm lịch Việt Nam (múi giờ UTC+7), theo thuật toán thiên văn của Hồ Ngọc Đức.

Điểm sóc (new moon) và kinh độ Mặt Trời quyết định tháng; tháng nhuận là tháng
đầu tiên không có trung khí. Kết quả từng năm âm được cache.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date
from functools import lru_cache

TZ = 7
_SYNODIC = 29.530588853
_EPOCH = 2415021.076998695
_JD_ORDINAL_OFFSET = 1721425  # date.toordinal() + 1721425 == Julian day number


@dataclass(frozen=True)
class LunarDate:
    day: int
    month: int
    year: int
    is_leap: bool


def _jd(d: date) -> int:
    return d.toordinal() + _JD_ORDINAL_OFFSET


def _date(jd: int) -> date:
    return date.fromordinal(jd - _JD_ORDINAL_OFFSET)


def _new_moon(k: int) -> float:
    t = k / 1236.85
    t2, t3 = t * t, t * t * t
    dr = math.pi / 180
    jd1 = 2415020.75933 + 29.53058868 * k + 0.0001178 * t2 - 0.000000155 * t3
    jd1 += 0.00033 * math.sin((166.56 + 132.87 * t - 0.009173 * t2) * dr)
    m = 359.2242 + 29.10535608 * k - 0.0000333 * t2 - 0.00000347 * t3
    mpr = 306.0253 + 385.81691806 * k + 0.0107306 * t2 + 0.00001236 * t3
    f = 21.2964 + 390.67050646 * k - 0.0016528 * t2 - 0.00000239 * t3
    c1 = (0.1734 - 0.000393 * t) * math.sin(m * dr) + 0.0021 * math.sin(2 * dr * m)
    c1 -= 0.4068 * math.sin(mpr * dr) - 0.0161 * math.sin(dr * 2 * mpr)
    c1 -= 0.0004 * math.sin(dr * 3 * mpr)
    c1 += 0.0104 * math.sin(dr * 2 * f) - 0.0051 * math.sin(dr * (m + mpr))
    c1 -= 0.0074 * math.sin(dr * (m - mpr)) - 0.0004 * math.sin(dr * (2 * f + m))
    c1 -= 0.0004 * math.sin(dr * (2 * f - m)) + 0.0006 * math.sin(dr * (2 * f + mpr))
    c1 += 0.0010 * math.sin(dr * (2 * f - mpr)) + 0.0005 * math.sin(dr * (2 * mpr + m))
    if t < -11:
        dt = 0.001 + 0.000839 * t + 0.0002261 * t2 - 0.00000845 * t3 - 0.000000081 * t * t3
    else:
        dt = -0.000278 + 0.000265 * t + 0.000262 * t2
    return jd1 + c1 - dt


def _sun_sector(jd_day: int) -> int:
    """Cung 30 độ (0..11) của kinh độ Mặt Trời lúc 0h giờ địa phương của ngày đó."""
    t = (jd_day - 0.5 - TZ / 24 - 2451545.0) / 36525
    t2 = t * t
    dr = math.pi / 180
    m = 357.52910 + 35999.05030 * t - 0.0001559 * t2 - 0.00000048 * t * t2
    l0 = 280.46645 + 36000.76983 * t + 0.0003032 * t2
    dl = (1.9146 - 0.004817 * t - 0.000014 * t2) * math.sin(dr * m)
    dl += (0.019993 - 0.000101 * t) * math.sin(dr * 2 * m) + 0.00029 * math.sin(dr * 3 * m)
    longitude = (l0 + dl) * dr
    longitude -= math.pi * 2 * math.floor(longitude / (math.pi * 2))
    return math.floor(longitude / math.pi * 6)


def _new_moon_day(k: int) -> int:
    return math.floor(_new_moon(k) + 0.5 + TZ / 24)


def _month11_start(year: int) -> int:
    """Ngày (số Julian) mùng 1 tháng 11 âm lịch chứa đông chí của năm dương `year`."""
    off = _jd(date(year, 12, 31)) - 2415021
    k = math.floor(off / _SYNODIC)
    nm = _new_moon_day(k)
    if _sun_sector(nm) >= 9:
        nm = _new_moon_day(k - 1)
    return nm


@lru_cache(maxsize=None)
def _span(year: int) -> tuple[tuple[int, int, bool], ...]:
    """Các tháng từ tháng 11 năm `year-1` tới trước tháng 11 năm `year`: (jd mùng 1, số tháng, nhuận)."""
    a11 = _month11_start(year - 1)
    b11 = _month11_start(year)
    n = round((b11 - a11) / _SYNODIC)
    k = math.floor((a11 - _EPOCH) / _SYNODIC + 0.5)
    leap_index = None
    if n == 13:
        i = 1
        arc = _sun_sector(_new_moon_day(k + i))
        while True:
            last = arc
            i += 1
            arc = _sun_sector(_new_moon_day(k + i))
            if arc == last or i >= 14:
                break
        leap_index = i - 1
    months = []
    number = 11
    for i in range(n):
        is_leap = i == leap_index
        if not is_leap and i > 0:
            number = number % 12 + 1
        months.append((_new_moon_day(k + i), number, is_leap))
    return tuple(months)


@lru_cache(maxsize=None)
def _year(year: int) -> tuple[tuple[int, int, bool, int], ...]:
    """Các tháng của năm âm `year`: (jd mùng 1, tháng, nhuận, số ngày), theo thứ tự thời gian."""
    # Tháng 11, 12 (kể cả nhuận) của năm âm đó nằm trong khoảng của năm kế tiếp.
    nxt = _span(year + 1)
    flat = [m for m in _span(year) if m[1] <= 10] + [m for m in nxt if m[1] >= 11]
    next_tet = next(m[0] for m in nxt if m[1] == 1)
    result = []
    for idx, (start, number, is_leap) in enumerate(flat):
        end = flat[idx + 1][0] if idx + 1 < len(flat) else next_tet
        result.append((start, number, is_leap, end - start))
    return tuple(result)


def tet_date(lunar_year: int) -> date:
    return _date(_year(lunar_year)[0][0])


def leap_month(lunar_year: int) -> int | None:
    for _, number, is_leap, _ in _year(lunar_year):
        if is_leap:
            return number
    return None


def month_length(month: int, lunar_year: int, is_leap: bool = False) -> int:
    for _, number, leap, length in _year(lunar_year):
        if number == month and leap == is_leap:
            return length
    raise ValueError(f"không có tháng âm {month}{' nhuận' if is_leap else ''} năm {lunar_year}")


def solar_to_lunar(d: date) -> LunarDate:
    jd = _jd(d)
    year = d.year
    if jd < _year(year)[0][0]:
        year -= 1
    months = _year(year)
    idx = bisect_right([m[0] for m in months], jd) - 1
    start, number, is_leap, _ = months[idx]
    return LunarDate(jd - start + 1, number, year, is_leap)


def lunar_to_solar(day: int, month: int, year: int, is_leap: bool = False) -> date:
    length = month_length(month, year, is_leap)  # ValueError nếu tháng không tồn tại
    if not 1 <= day <= length:
        raise ValueError(f"ngày âm {day} không tồn tại trong tháng {month}/{year} ({length} ngày)")
    for start, number, leap, _ in _year(year):
        if number == month and leap == is_leap:
            return _date(start + day - 1)
    raise AssertionError("không tới được")


def anniversary_date(
    death_day: int, death_month: int, death_is_leap: bool, lunar_year: int
) -> date:
    """Ngày dương của giỗ trong năm âm `lunar_year`.

    Mất trong tháng nhuận: cúng tháng thường cùng số. Mất ngày 30 mà tháng đó năm
    này chỉ có 29 ngày: cúng ngày 29.
    """
    day = min(death_day, month_length(death_month, lunar_year))
    return lunar_to_solar(day, death_month, lunar_year)
