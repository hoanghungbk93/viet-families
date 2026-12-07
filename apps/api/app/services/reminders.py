"""Worker nhắc giờ học và nhắc giỗ.

Giờ lưu UTC, luật nhắc tính theo giờ VN. Chống gửi trùng: ghi `reminder_deliveries` (ON CONFLICT DO NOTHING)
và COMMIT trước khi push; chỉ push cho những dòng ghi được. Hệ quả: tối đa một lần (at-most-once), worker
chết giữa chừng thì mất lời nhắc đó chứ không bao giờ gửi đôi.
"""

import logging
import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timeutil import to_vn, vn_today
from app.models import DeviceToken, Membership, Person, ReminderDelivery, ReminderPref, Schedule, ScheduleException, User
from app.notify import templates
from app.notify.push import DEVICE_NOT_REGISTERED, PushMessage, PushProvider
from app.services.anniversaries import anniversary_of
from app.services.lunar import solar_to_lunar
from app.services.occurrences import expand_occurrences

log = logging.getLogger("app.reminders")

ANNIVERSARY_FROM_HOUR = 8  # [08:00, 21:00) giờ VN
ANNIVERSARY_TO_HOUR = 21
MILESTONES = {7: "d7", 1: "d1", 0: "d0"}
INSERT_CHUNK = 1000


@dataclass(frozen=True)
class Candidate:
    kind: str  # 'class' | 'anniversary'
    ref_id: int
    occurs_on: date
    milestone: str
    group_id: int
    person_id: int
    title: str
    body: str

    @property
    def key(self) -> tuple:
        return (self.kind, self.ref_id, self.occurs_on, self.milestone)


async def _class_candidates(session: AsyncSession, now: datetime, today: date) -> list[Candidate]:
    # Ngày VN hôm qua..mai: phủ ranh giới nửa đêm giữa giờ UTC của server và giờ VN của luật.
    lo, hi = today - timedelta(days=1), today + timedelta(days=1)
    schedules = (
        await session.execute(
            select(Schedule).where(
                Schedule.remind_minutes_before > 0,
                Schedule.valid_from <= hi,
                (Schedule.valid_to.is_(None)) | (Schedule.valid_to >= lo),
            )
        )
    ).scalars().all()
    if not schedules:
        return []
    by_id = {s.id: s for s in schedules}
    exceptions = (
        await session.execute(
            select(ScheduleException).where(
                ScheduleException.schedule_id.in_(by_id), ScheduleException.date.between(lo, hi)
            )
        )
    ).scalars().all()
    names = {
        pid: name
        for pid, name in (
            await session.execute(select(Person.id, Person.full_name).where(Person.id.in_({s.person_id for s in schedules})))
        ).all()
    }
    out = []
    for occ in expand_occurrences(schedules, exceptions, lo, hi):
        if occ.remind_minutes_before <= 0:
            continue
        if not (occ.start - timedelta(minutes=occ.remind_minutes_before) <= now < occ.start):
            continue
        minutes_left = max(1, math.ceil((occ.start - now).total_seconds() / 60))
        title, body = templates.class_reminder(
            names[occ.person_id], occ.title, to_vn(occ.start).time(), minutes_left, occ.location
        )
        out.append(
            Candidate("class", occ.schedule_id, occ.date, "class", by_id[occ.schedule_id].group_id, occ.person_id, title, body)
        )
    return out


async def _anniversary_candidates(session: AsyncSession, now: datetime, today: date) -> list[Candidate]:
    if not ANNIVERSARY_FROM_HOUR <= to_vn(now).hour < ANNIVERSARY_TO_HOUR:
        return []
    people = (
        await session.execute(
            select(Person).where(
                Person.is_deceased.is_(True), Person.death_lunar_day.is_not(None), Person.death_lunar_month.is_not(None)
            )
        )
    ).scalars().all()
    this_year = solar_to_lunar(today).year
    out = []
    for p in people:
        for lunar_year in (this_year, this_year + 1):  # năm sau: giỗ đầu năm âm (Tết) khi còn đang cuối năm dương
            d = anniversary_of(p, lunar_year)
            if d is None:
                continue
            milestone = MILESTONES.get((d - today).days)
            if milestone is None:
                continue
            title, body = templates.anniversary_reminder(
                p.full_name, (d - today).days, p.death_lunar_day, p.death_lunar_month, d
            )
            out.append(Candidate("anniversary", p.id, d, milestone, p.group_id, p.id, title, body))
    return out


async def active_members_and_prefs(
    session: AsyncSession, group_ids: set[int], kinds: tuple[str, ...]
) -> tuple[list[tuple[int, int]], dict[tuple[int, str, int | None], bool]]:
    """((group_id, user_id) của thành viên còn hoạt động, tuỳ chọn nhắc) cho các Nhà. Dùng chung với Live Activity.

    Tài khoản bị khoá (User.is_active false) không bao giờ là người nhận.
    """
    members = [
        (g, u)
        for g, u in (
            await session.execute(
                select(Membership.group_id, Membership.user_id)
                .join(User, User.id == Membership.user_id)
                .where(Membership.group_id.in_(group_ids), User.is_active.is_(True))
            )
        ).all()
    ]
    users = {u for _, u in members}
    prefs = {
        (r.user_id, r.kind, r.person_id): r.enabled
        for r in (
            await session.execute(select(ReminderPref).where(ReminderPref.user_id.in_(users), ReminderPref.kind.in_(kinds)))
        ).scalars()
    }
    return members, prefs


def pref_enabled(prefs: dict[tuple[int, str, int | None], bool], user_id: int, kind: str, person_id: int) -> bool:
    """Tuỳ chọn riêng theo người (person_id) thắng tuỳ chọn chung theo loại (person_id null); chưa đặt thì bật."""
    return prefs.get((user_id, kind, person_id), prefs.get((user_id, kind, None), True))


async def _recipients(session: AsyncSession, cands: list[Candidate]) -> list[tuple[int, Candidate, list[str]]]:
    """(user_id, candidate, expo tokens) cho mỗi người nhận có thiết bị và không tắt nhắc này."""
    members, prefs = await active_members_and_prefs(session, {c.group_id for c in cands}, ("class", "anniversary"))
    tokens: dict[int, list[str]] = {}
    for uid, tok in (
        await session.execute(
            select(DeviceToken.user_id, DeviceToken.expo_token).where(DeviceToken.user_id.in_({u for _, u in members})).order_by(DeviceToken.id)
        )
    ).all():
        tokens.setdefault(uid, []).append(tok)
    by_group: dict[int, list[int]] = {}
    for g, u in members:
        if u in tokens:  # không có thiết bị thì không ghi delivery: sau này đăng ký thiết bị vẫn còn nhận được
            by_group.setdefault(g, []).append(u)
    return [
        (u, c, tokens[u]) for c in cands for u in by_group.get(c.group_id, []) if pref_enabled(prefs, u, c.kind, c.person_id)
    ]


async def run_reminders(session: AsyncSession, push: PushProvider, now: datetime) -> int:
    """Gửi các lời nhắc tới hạn tại `now`. Trả số push gửi thành công."""
    today = vn_today(now)
    cands = await _class_candidates(session, now, today) + await _anniversary_candidates(session, now, today)
    if not cands:
        return 0
    targets = await _recipients(session, cands)
    await session.commit()  # kết thúc transaction đọc (không ghi gì); phần dưới dùng transaction ghi ngắn
    if not targets:
        return 0

    rows = sorted(
        {(u, *c.key) for u, c, _ in targets}, key=lambda r: (r[0], r[1], r[2], r[3], r[4])  # cùng thứ tự giữa các worker: tránh deadlock
    )
    won: set[tuple] = set()
    for i in range(0, len(rows), INSERT_CHUNK):
        chunk = rows[i : i + INSERT_CHUNK]
        stmt = (
            pg_insert(ReminderDelivery)
            .values([dict(user_id=u, kind=k, ref_id=r, occurs_on=d, milestone=m) for u, k, r, d, m in chunk])
            .on_conflict_do_nothing(constraint="uq_reminder_deliveries_key")
            .returning(ReminderDelivery.user_id, ReminderDelivery.kind, ReminderDelivery.ref_id, ReminderDelivery.occurs_on, ReminderDelivery.milestone)
        )
        won.update(tuple(r) for r in (await session.execute(stmt)).all())
    await session.commit()  # commit TRƯỚC khi push

    messages: list[PushMessage] = []
    for u, c, toks in targets:
        if (u, *c.key) in won:
            data = {"kind": c.kind, "person_id": c.person_id, "ref_id": c.ref_id, "date": c.occurs_on.isoformat()}
            messages.extend(PushMessage(to=t, title=c.title, body=c.body, data=data) for t in toks)
    if not messages:
        return 0
    results = await push.send(messages)
    dead = {m.to for m, r in zip(messages, results, strict=True) if r.error == DEVICE_NOT_REGISTERED}
    if dead:
        await session.execute(delete(DeviceToken).where(DeviceToken.expo_token.in_(dead)))
        await session.commit()
    failed = [r.error for r in results if not r.ok and r.error != DEVICE_NOT_REGISTERED]
    if failed:
        log.warning("push lỗi %d/%d tin: %s", len(failed), len(messages), sorted(set(failed)))
    return sum(1 for r in results if r.ok)
