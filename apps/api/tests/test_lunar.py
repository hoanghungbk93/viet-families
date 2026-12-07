import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.services.lunar import (
    LunarDate,
    anniversary_date,
    leap_month,
    lunar_to_solar,
    month_length,
    solar_to_lunar,
    tet_date,
)

VECTORS = json.loads(
    (Path(__file__).resolve().parents[3] / "packages" / "lunar" / "vectors.json").read_text(
        encoding="utf8"
    )
)
MUST_TET = {
    1985: "1985-01-21", 2007: "2007-02-17", 2020: "2020-01-25", 2023: "2023-01-22",
    2024: "2024-02-10", 2025: "2025-01-29", 2026: "2026-02-17", 2027: "2027-02-06",
}
MUST_LEAP = {2020: 4, 2023: 2, 2025: 6, 2028: 5}


def test_vectors_contain_required_values():
    for y, v in MUST_TET.items():
        assert VECTORS["tet"][str(y)] == v
    for y, v in MUST_LEAP.items():
        assert VECTORS["leap"][str(y)] == v


def test_tet_vectors():
    for y, s in VECTORS["tet"].items():
        assert tet_date(int(y)) == date.fromisoformat(s), y


def test_leap_vectors():
    for y, m in VECTORS["leap"].items():
        assert leap_month(int(y)) == m, y


def test_pairs_roundtrip():
    assert len(VECTORS["pairs"]) >= 50
    for p in VECTORS["pairs"]:
        solar = date.fromisoformat(p["solar"])
        lunar = LunarDate(p["day"], p["month"], p["year"], p["leap"])
        assert solar_to_lunar(solar) == lunar, p
        assert lunar_to_solar(p["day"], p["month"], p["year"], p["leap"]) == solar, p


def test_invalid_lunar_raises():
    assert VECTORS["short_months"]
    for s in VECTORS["short_months"]:
        with pytest.raises(ValueError):
            lunar_to_solar(30, s["month"], s["year"], s["leap"])
    with pytest.raises(ValueError):
        lunar_to_solar(10, 3, 2027, True)  # 2027 has no leap month 3
    with pytest.raises(ValueError):
        lunar_to_solar(10, 13, 2027)
    with pytest.raises(ValueError):
        lunar_to_solar(0, 1, 2027)


def test_month_length_matches_short_months():
    for s in VECTORS["short_months"]:
        assert month_length(s["month"], s["year"], s["leap"]) == 29
    assert month_length(4, 2020, True) in (29, 30)


def test_anniversary_leap_month_uses_regular_month():
    assert anniversary_date(10, 4, True, 2027) == lunar_to_solar(10, 4, 2027)


def test_anniversary_day30_short_month():
    s = next(s for s in VECTORS["short_months"] if not s["leap"])
    m, y = s["month"], s["year"]
    assert month_length(m, y) == 29
    assert anniversary_date(30, m, False, y) == lunar_to_solar(29, m, y)


def test_anniversary_plain():
    assert anniversary_date(15, 7, False, 2026) == lunar_to_solar(15, 7, 2026)


def test_every_day_2000_2040_roundtrip():
    d = date(2000, 1, 1)
    end = date(2040, 12, 31)
    prev = None
    while d <= end:
        l = solar_to_lunar(d)
        assert lunar_to_solar(l.day, l.month, l.year, l.is_leap) == d
        if prev is not None:  # consecutive days advance by exactly one lunar day or start a month
            assert l.day == prev.day + 1 or l.day == 1
        prev = l
        d += timedelta(days=1)
