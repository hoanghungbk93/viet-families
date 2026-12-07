"""Câu chữ push gửi cho người dùng (tiếng Việt)."""

from datetime import date, time

_ANNIVERSARY_WHEN = {7: "Còn 7 ngày", 1: "Ngày mai", 0: "Hôm nay"}


def class_reminder(child: str, title: str, start_vn: time, minutes_left: int, location: str | None) -> tuple[str, str]:
    body = f"Còn {minutes_left} phút"
    if location:
        body += f" · {location}"
    return f"{child}: {title} lúc {start_vn:%H:%M}", body


def anniversary_reminder(name: str, days_left: int, lunar_day: int, lunar_month: int, on: date) -> tuple[str, str]:
    when = _ANNIVERSARY_WHEN[days_left]
    return f"Giỗ {name}", f"{when} · {lunar_day:02d}/{lunar_month:02d} âm lịch ({on:%d/%m/%Y})"


def class_live_activity(child: str, title: str, start_vn: time, location: str | None) -> tuple[str, str]:
    """(title, subtitle) của thẻ Live Activity buổi học: "Bin · Toán" / "14:00 · P.101"."""
    subtitle = f"{start_vn:%H:%M}"
    if location:
        subtitle += f" · {location}"
    return f"{child} · {title}", subtitle
