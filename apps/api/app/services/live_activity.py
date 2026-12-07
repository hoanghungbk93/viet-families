"""Live Activity buổi học qua APNs.

- Bật thẻ (push-to-start): buổi học bắt đầu trong vòng 60 phút tới, giờ VN 06:00-22:00, cho người theo dõi con
  đó (tuỳ chọn `live_activity`, mặc định bật) có token 'start'.
- Tắt thẻ: hết tiết thì gửi event "end" bằng token 'update' của thẻ rồi xoá token.

Chống gửi đôi giữa các worker: mỗi (token, thẻ) được "giành" bằng một UPDATE có điều kiện (ghi `sent[key]`) và
COMMIT trước khi gọi APNs; việc tắt thẻ giành bằng DELETE ... RETURNING. Hệ quả: tối đa một lần. Riêng khi APNs
lỗi tạm thì nhả lại phần đã giành (gỡ key) để phút sau thử lại, vì lần đó chắc chắn chưa có push nào tới máy.
"""

import json
import logging
import time
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta

import httpx
import jwt
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.timeutil import to_vn, vn_today
from app.models import LiveActivityToken, Person, Schedule, ScheduleException
from app.notify import templates
from app.schemas.notify import parse_activity_key
from app.services.occurrences import Occurrence, expand_occurrences
from app.services.reminders import active_members_and_prefs, pref_enabled

log = logging.getLogger("app.live_activity")

ATTRIBUTES_TYPE = "ClassActivityAttributes"  # tên struct ActivityAttributes phía iOS: phải khớp
START_LEAD = timedelta(minutes=60)
START_FROM_HOUR = 6  # chỉ bật thẻ mới trong [06:00, 22:00) giờ VN
START_TO_HOUR = 22
SENT_KEEP = timedelta(days=2)
DEAD_TOKEN_REASONS = {"BadDeviceToken", "Unregistered", "ExpiredToken", "DeviceTokenNotForTopic"}
JWT_TTL_SECONDS = 50 * 60  # Apple cho tối đa 60 phút

_jwt_cache: tuple[str, float] | None = None
_warned_unconfigured = False


def activity_key(occ: Occurrence) -> str:
    return f"class:{occ.schedule_id}:{occ.date.isoformat()}"


def _auth_token() -> str:
    global _jwt_cache
    if _jwt_cache and time.time() - _jwt_cache[1] < JWT_TTL_SECONDS:
        return _jwt_cache[0]
    with open(settings.apns_key_path) as f:
        key = f.read()
    now = time.time()
    token = jwt.encode({"iss": settings.apns_team_id, "iat": int(now)}, key, algorithm="ES256", headers={"kid": settings.apns_key_id})
    _jwt_cache = (token, now)
    return token


async def apns_send(client: httpx.AsyncClient, token: str, payload: dict) -> tuple[int, str]:
    """Gửi một push Live Activity. Trả (status, reason); 200 là thành công."""
    r = await client.post(
        f"{settings.apns_host}/3/device/{token}",
        content=json.dumps(payload, ensure_ascii=False).encode(),
        headers={
            "authorization": f"bearer {_auth_token()}",
            "apns-push-type": "liveactivity",
            "apns-topic": f"{settings.apns_bundle_id}.push-type.liveactivity",
            "apns-priority": "10",
        },
    )
    reason = ""
    if r.status_code != 200:
        try:
            reason = r.json().get("reason", "")
        except ValueError:
            reason = r.text[:100]
    return r.status_code, reason


def _content_state(occ: Occurrence, child: str) -> dict:
    title, subtitle = templates.class_live_activity(child, occ.title, to_vn(occ.start).time(), occ.location)
    return {"title": title, "subtitle": subtitle, "countdownToMs": int(occ.start.timestamp() * 1000)}


def start_payload(occ: Occurrence, child: str, now: datetime) -> dict:
    state = _content_state(occ, child)
    return {
        "aps": {
            "timestamp": int(now.timestamp()),
            "event": "start",
            "content-state": state,
            "attributes-type": ATTRIBUTES_TYPE,
            "attributes": {"name": activity_key(occ)},
            "alert": {"title": state["title"], "body": state["subtitle"]},  # không có sound: thẻ bật im lặng
        }
    }


def end_payload(state: dict, now: datetime) -> dict:
    ts = int(now.timestamp())
    return {"aps": {"timestamp": ts, "event": "end", "content-state": state, "dismissal-date": ts}}


async def _occurrences(session: AsyncSession, schedule_ids: set[int] | None, lo: date, hi: date) -> list[tuple[Occurrence, int]]:
    """(buổi học, group_id)."""
    q = select(Schedule).where(Schedule.valid_from <= hi, (Schedule.valid_to.is_(None)) | (Schedule.valid_to >= lo))
    if schedule_ids is not None:
        q = q.where(Schedule.id.in_(schedule_ids))
    schedules = (await session.execute(q)).scalars().all()
    if not schedules:
        return []
    exceptions = (
        await session.execute(
            select(ScheduleException).where(
                ScheduleException.schedule_id.in_([s.id for s in schedules]), ScheduleException.date.between(lo, hi)
            )
        )
    ).scalars().all()
    group_of = {s.id: s.group_id for s in schedules}
    return [(o, group_of[o.schedule_id]) for o in expand_occurrences(schedules, exceptions, lo, hi)]


_CLAIM = text(
    """
    UPDATE live_activity_tokens
    SET sent = (
        SELECT COALESCE(jsonb_object_agg(k, v), '{}'::jsonb)
        FROM jsonb_each(sent) AS t(k, v)
        WHERE (v #>> '{}')::timestamptz > CAST(:cutoff AS timestamptz)
    ) || jsonb_build_object(CAST(:key AS text), CAST(:now AS text))
    WHERE id = :id AND NOT jsonb_exists(sent, CAST(:key AS text))
    RETURNING id
    """
)


async def _claim(session: AsyncSession, token_id: int, key: str, now: datetime) -> bool:
    got = (await session.execute(_CLAIM, {"id": token_id, "key": key, "now": now.isoformat(), "cutoff": now - SENT_KEEP})).first()
    await session.commit()
    return got is not None


async def _release(session: AsyncSession, token_id: int, key: str) -> None:
    await session.execute(text("UPDATE live_activity_tokens SET sent = sent - CAST(:key AS text) WHERE id = :id"), {"id": token_id, "key": key})
    await session.commit()


def _is_dead(status: int, reason: str) -> bool:
    return status == 410 or reason in DEAD_TOKEN_REASONS


async def _start_cards(session: AsyncSession, http: httpx.AsyncClient, now: datetime) -> int:
    if not START_FROM_HOUR <= to_vn(now).hour < START_TO_HOUR:
        return 0
    today = vn_today(now)
    occs = [
        (o, g)
        for o, g in await _occurrences(session, None, today - timedelta(days=1), today + timedelta(days=1))
        if o.start - START_LEAD <= now < o.start
    ]
    if not occs:
        return 0
    members, prefs = await active_members_and_prefs(session, {g for _, g in occs}, ("live_activity",))
    users_in = defaultdict(list)
    for g, u in members:
        users_in[g].append(u)
    tokens = defaultdict(list)
    for t in (
        await session.execute(
            select(LiveActivityToken).where(LiveActivityToken.kind == "start", LiveActivityToken.user_id.in_({u for _, u in members})).order_by(LiveActivityToken.id)
        )
    ).scalars():
        tokens[t.user_id].append((t.id, t.token, t.sent or {}))
    names = dict((await session.execute(select(Person.id, Person.full_name).where(Person.id.in_({o.person_id for o, _ in occs})))).all())
    await session.commit()  # kết thúc transaction đọc

    sent_ok = 0
    for occ, group_id in occs:
        key = activity_key(occ)
        for u in users_in[group_id]:
            if not pref_enabled(prefs, u, "live_activity", occ.person_id):
                continue
            for token_id, token, sent in tokens[u]:
                if key in sent or not await _claim(session, token_id, key, now):
                    continue
                if await _push(session, http, token_id, token, start_payload(occ, names[occ.person_id], now), key):
                    sent_ok += 1
    return sent_ok


async def _push(session: AsyncSession, http: httpx.AsyncClient, token_id: int, token: str, payload: dict, release_key: str | None) -> bool:
    """Gửi một push. Token chết thì xoá; lỗi tạm thì nhả phần đã giành (nếu có). True khi APNs nhận."""
    try:
        status, reason = await apns_send(http, token, payload)
    except Exception as exc:
        log.warning("APNs lỗi mạng/ký: %r", exc)
        status, reason = 0, "transport"
    if status == 200:
        return True
    if _is_dead(status, reason):
        await session.execute(delete(LiveActivityToken).where(LiveActivityToken.id == token_id))
        await session.commit()
    else:
        log.warning("APNs từ chối live activity: %s %s", status, reason)
        if release_key is not None:
            await _release(session, token_id, release_key)
    return False


async def _end_cards(session: AsyncSession, http: httpx.AsyncClient, now: datetime) -> int:
    rows = (await session.execute(select(LiveActivityToken.id, LiveActivityToken.token, LiveActivityToken.activity_key).where(LiveActivityToken.kind == "update"))).all()
    parsed = {(i, t): parse_activity_key(k or "") for i, t, k in rows}
    sched_ids = {p[0] for p in parsed.values() if p}
    dates = [p[1] for p in parsed.values() if p]
    by_key: dict[tuple[int, date], Occurrence] = {}
    if sched_ids:
        for o, _ in await _occurrences(session, sched_ids, min(dates), max(dates)):
            by_key[(o.schedule_id, o.date)] = o
    names = dict((await session.execute(select(Person.id, Person.full_name).where(Person.id.in_({o.person_id for o in by_key.values()})))).all()) if by_key else {}
    await session.commit()

    sent_ok = 0
    for (token_id, token), p in parsed.items():
        occ = by_key.get(p) if p else None
        if p is not None and occ is not None and now < occ.end:
            continue  # buổi học còn đang chờ hoặc đang diễn ra
        # hết tiết, buổi bị huỷ/xoá, hoặc key hỏng: tắt thẻ. Giành bằng DELETE ... RETURNING.
        claimed = (await session.execute(delete(LiveActivityToken).where(LiveActivityToken.id == token_id).returning(LiveActivityToken.id))).first()
        await session.commit()
        if claimed is None:
            continue
        state = _content_state(occ, names[occ.person_id]) if occ else {"title": "", "subtitle": "", "countdownToMs": 0}
        try:
            status, reason = await apns_send(http, token, end_payload(state, now))
        except Exception as exc:
            log.warning("APNs lỗi khi tắt thẻ: %r", exc)
            continue
        if status == 200:
            sent_ok += 1
        else:
            log.warning("APNs từ chối end: %s %s", status, reason)
    return sent_ok


async def run_live_activities(session: AsyncSession, http: httpx.AsyncClient, now: datetime) -> int:
    """Bật thẻ sắp tới giờ và tắt thẻ đã hết tiết. Trả số push APNs nhận."""
    global _warned_unconfigured
    if not settings.apns_key_path:
        if not _warned_unconfigured:
            _warned_unconfigured = True
            log.info("APNs chưa cấu hình (apns_key_path rỗng): bỏ qua Live Activity")
        return 0
    return await _start_cards(session, http, now) + await _end_cards(session, http, now)
