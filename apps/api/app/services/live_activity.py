"""Live Activity buổi học qua APNs.

- Bật thẻ (push-to-start): buổi học bắt đầu trong vòng 60 phút tới, giờ VN 06:00-22:00, cho người theo dõi con
  đó (cả tuỳ chọn `class` lẫn `live_activity` của con đó đều bật; mặc định bật) có token 'start'.
- Tắt thẻ: hết tiết thì gửi event "end" bằng token 'update' của thẻ rồi xoá token.

Chống gửi đôi giữa các worker: mỗi (token, thẻ) được "giành" bằng một UPDATE có điều kiện (ghi `sent[key]`) và
COMMIT trước khi gọi APNs. Hệ quả: tối đa một lần (push-to-start không tự khử trùng nên gửi đôi = hai thẻ).
Chỉ nhả phần đã giành khi chắc chắn máy chưa nhận: APNs trả 429/5xx, hoặc lỗi trước khi request đi (ConnectError,
ConnectTimeout, PoolTimeout, lỗi đọc khoá/ký JWT). Lỗi mơ hồ (ReadTimeout, đứt kết nối giữa chừng) và 4xx vĩnh viễn
(BadTopic, ...) thì giữ. Tắt thẻ thì gửi trước rồi mới xoá token; gửi đôi "end" vô hại nên lỗi tạm cứ thử lại.

Hợp đồng với iOS (kế hoạch app phải khớp):
- `attributes-type` = ATTRIBUTES_TYPE ("ClassActivityAttributes").
- `attributes` = {"activityKey": "class:{schedule_id}:{YYYY-MM-DD}"}; app báo token update kèm đúng key này.
- `content-state` = {title, subtitle, countdownToMs}; `stale-date` = giờ hết tiết (epoch giây).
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
KEY_WINDOW_DAYS = 2  # activity_key ngoài ±2 ngày so với hôm nay VN là cũ: tắt luôn, không mở rộng lịch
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
            "attributes": {"activityKey": activity_key(occ)},
            "stale-date": int(occ.end.timestamp()),  # lỡ mất push end thì thẻ vẫn hết hạn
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
    members, prefs = await active_members_and_prefs(session, {g for _, g in occs}, ("class", "live_activity"))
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
            # Tắt theo dõi lớp của con đó (kind 'class') cũng tắt thẻ Live Activity của con đó.
            if not (pref_enabled(prefs, u, "class", occ.person_id) and pref_enabled(prefs, u, "live_activity", occ.person_id)):
                continue
            for token_id, token, sent in tokens[u]:
                if key in sent or not await _claim(session, token_id, key, now):
                    continue
                if await _push(session, http, token_id, token, start_payload(occ, names[occ.person_id], now), key):
                    sent_ok += 1
    return sent_ok


async def _send(http: httpx.AsyncClient, token: str, payload: dict) -> tuple[int, str, bool]:
    """(status, reason, chắc chắn chưa tới APNs/được APNs báo thử lại). Lỗi mạng: status 0."""
    try:
        status, reason = await apns_send(http, token, payload)
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, OSError, jwt.PyJWTError, ValueError) as exc:
        log.warning("APNs chưa gửi được (request chưa đi): %r", exc)
        return 0, type(exc).__name__, True
    except Exception as exc:  # ReadTimeout, đứt kết nối giữa chừng...: không biết APNs đã nhận chưa
        log.warning("APNs lỗi mơ hồ: %r", exc)
        return 0, type(exc).__name__, False
    return status, reason, status == 429 or status >= 500


async def _push(session: AsyncSession, http: httpx.AsyncClient, token_id: int, token: str, payload: dict, key: str) -> bool:
    """Gửi push-to-start. Token chết thì xoá; nhả phần đã giành chỉ khi chắc máy chưa nhận. True khi APNs nhận."""
    status, reason, retryable = await _send(http, token, payload)
    if status == 200:
        return True
    if _is_dead(status, reason):
        await session.execute(delete(LiveActivityToken).where(LiveActivityToken.id == token_id))
        await session.commit()
    elif retryable:
        await _release(session, token_id, key)
    else:
        log.warning("APNs không nhận live activity (giữ claim): %s %s", status, reason)
    return False


async def _end_cards(session: AsyncSession, http: httpx.AsyncClient, now: datetime) -> int:
    rows = (
        await session.execute(
            select(LiveActivityToken.id, LiveActivityToken.user_id, LiveActivityToken.token, LiveActivityToken.activity_key).where(
                LiveActivityToken.kind == "update"
            )
        )
    ).all()
    today = vn_today(now)
    lo, hi = today - timedelta(days=KEY_WINDOW_DAYS), today + timedelta(days=KEY_WINDOW_DAYS)
    parsed = {}
    for i, u, t, k in rows:
        p = parse_activity_key(k or "")
        parsed[(i, u, t)] = p if p is not None and lo <= p[1] <= hi else None  # None: hỏng hoặc cũ, không mở rộng lịch
    ids_by_date: dict[date, set[int]] = defaultdict(set)
    for p in parsed.values():
        if p:
            ids_by_date[p[1]].add(p[0])
    by_key: dict[tuple[int, date], tuple[Occurrence, int]] = {}
    for d, sids in ids_by_date.items():  # mỗi key một ngày: không bao giờ mở rộng khoảng dài
        for o, g in await _occurrences(session, sids, d, d):
            by_key[(o.schedule_id, o.date)] = (o, g)
    members, _ = await active_members_and_prefs(session, {g for _, g in by_key.values()}, ()) if by_key else ([], {})
    member_set = set(members)
    names = dict((await session.execute(select(Person.id, Person.full_name).where(Person.id.in_({o.person_id for o, _ in by_key.values()})))).all()) if by_key else {}
    await session.commit()

    sent_ok = 0
    for (token_id, user_id, token), p in parsed.items():
        hit = by_key.get(p) if p else None
        if p is not None and hit is not None and now < hit[0].end:
            continue  # buổi học còn đang chờ hoặc đang diễn ra
        # hết tiết, buổi bị huỷ/xoá, key hỏng/cũ, hoặc người giữ token không còn trong Nhà: tắt thẻ (không lộ tên con khi không còn quyền)
        occ, group_id = hit if hit else (None, None)
        if occ is not None and (group_id, user_id) in member_set:
            state = _content_state(occ, names[occ.person_id])
        else:
            state = {"title": "", "subtitle": "", "countdownToMs": 0}
        status, reason, retryable = await _send(http, token, end_payload(state, now))
        if status == 200:
            sent_ok += 1
        elif retryable or status == 0:
            continue  # lỗi tạm: giữ token, phút sau gửi lại (gửi đôi end vô hại)
        else:
            log.warning("APNs không nhận end, xoá token: %s %s", status, reason)
        await session.execute(delete(LiveActivityToken).where(LiveActivityToken.id == token_id))
        await session.commit()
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
