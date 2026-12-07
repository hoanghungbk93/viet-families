"""Parse yearly calendar pages saved from xemlicham.com into a day-by-day table.

Only reads the downloaded HTML files; never runs anything from them.
Usage: python3 -I extract_xemlicham.py <dir with YYYY.html> <out days.json>
Output: list of [solar_iso, lunar_day, lunar_month, lunar_year, is_leap]
"""
import datetime as dt
import json
import re
import sys
from pathlib import Path

LUNAR = re.compile(r"^(\d+)(?:/(\d+))?\s*(\(nhuận\))?$")
HEAD = re.compile(r"^THÁNG (\d+) NĂM (\d+)$")


def tokens(path: Path):
    t = path.read_text(encoding="utf8")
    t = re.sub(r"<script.*?</script>|<style.*?</style>", "", t, flags=re.S)
    t = re.sub(r"<[^>]+>", "|", t)
    return [x.strip() for x in t.split("|") if x.strip()]


def parse_year(path: Path, year: int):
    toks = tokens(path)
    out = []
    i = 0
    cur = None  # (month, year) of month block
    while i < len(toks):
        m = HEAD.match(toks[i])
        if m:
            cur = (int(m.group(1)), int(m.group(2)))
            assert cur[1] == year, (path, cur)
            i += 1
            continue
        if cur and toks[i].isdigit() and i + 1 < len(toks) and LUNAR.match(toks[i + 1]):
            d = int(toks[i])
            lm = LUNAR.match(toks[i + 1])
            out.append((dt.date(cur[1], cur[0], d), int(lm.group(1)),
                        int(lm.group(2)) if lm.group(2) else None, bool(lm.group(3))))
            i += 2
            continue
        i += 1
    return out


def main(src, dst):
    rows = []
    for y in range(1900, 2101):
        rows += parse_year(Path(src) / f"{y}.html", y)
    # sanity: contiguous solar days
    for a, b in zip(rows, rows[1:]):
        assert (b[0] - a[0]).days == 1, (a, b)
    assert rows[0][0] == dt.date(1900, 1, 1) and rows[-1][0] == dt.date(2100, 12, 31)
    res = []
    month, leap, year = None, False, None
    for d, ld, lm, lleap in rows:
        if lm is not None:
            month, leap = lm, lleap
            if month == 1 and ld == 1:
                year = d.year
        elif month is None:
            raise SystemExit("first day lacks month marker")
        if year is None:
            year = d.year - 1  # before first Tet of 1900
        res.append([d.isoformat(), ld, month, year, leap])
    json.dump(res, open(dst, "w"))
    print(len(res), "days")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
