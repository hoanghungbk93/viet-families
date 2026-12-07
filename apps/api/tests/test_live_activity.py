import asyncio
import json
from datetime import UTC, date, datetime, time, timedelta

import httpx
import jwt
import pytest
import respx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select, update

from app.core.config import settings
from app.core.db import SessionLocal
from app.models import LiveActivityToken, ReminderPref, User
from app.services import live_activity
from app.services.live_activity import activity_key, apns_send, run_live_activities
from tests.test_devices import API
from tests.test_households import authed
from tests.test_reminders import house, person, sched

HOST = "https://apns.test"
BUNDLE = "vn.test.giadinh"
START_TOK = "a1" * 32
UPD_TOK = "b2" * 32
# Thứ Hai 14/12/2026, tiết 14:00-15:00 giờ VN = 07:00-08:00 UTC
CLASS_START = datetime(2026, 12, 14, 7, 0, tzinfo=UTC)
NOW = CLASS_START - timedelta(minutes=30)  # 13:30 VN
KEY_DAY = "2026-12-14"


@pytest.fixture
def apns(tmp_path, monkeypatch):
    pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    path = tmp_path / "AuthKey.p8"
    path.write_bytes(pem)
    pub = serialization.load_pem_private_key(pem, None).public_key()
    monkeypatch.setattr(settings, "apns_key_path", str(path))
    monkeypatch.setattr(settings, "apns_key_id", "KEYID12345")
    monkeypatch.setattr(settings, "apns_team_id", "TEAM123456")
    monkeypatch.setattr(settings, "apns_bundle_id", BUNDLE)
    monkeypatch.setattr(settings, "apns_host", HOST)
    monkeypatch.setattr(live_activity, "_jwt_cache", None)
    monkeypatch.setattr(live_activity, "_warned_unconfigured", False)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url__startswith=f"{HOST}/3/device/").respond(200)
        route.public_key = pub
        yield route


def bodies(route):
    return [(c.request.url.path.rsplit("/", 1)[1], json.loads(c.request.content)) for c in route.calls]


async def setup(session, *, start_tok=True, upd_tok=False, **kw):
    g, (a, b) = await house(session, tokens=False)
    p = await person(session, g)
    s = await sched(session, g, p, weekday=1, start_time=time(14, 0), end_time=time(15, 0), title="Toán", location="P.101", **kw)
    if start_tok:
        session.add(LiveActivityToken(user_id=a.id, kind="start", token=START_TOK))
    if upd_tok:
        session.add(LiveActivityToken(user_id=a.id, kind="update", token=UPD_TOK, activity_key=f"class:{s.id}:{KEY_DAY}"))
    await session.commit()
    return g, a, b, p, s


async def run(now):
    async with SessionLocal() as s, httpx.AsyncClient() as http:
        return await run_live_activities(s, http, now)


async def test_start_sent_once_60min_before(session, apns):
    g, a, b, p, s = await setup(session)
    sid = s.id
    assert await run(CLASS_START - timedelta(minutes=61)) == 0
    assert apns.call_count == 0
    assert await run(NOW) == 1
    [(tok, body)] = bodies(apns)
    aps = body["aps"]
    assert tok == START_TOK
    assert aps["event"] == "start" and aps["attributes-type"] == live_activity.ATTRIBUTES_TYPE
    assert aps["content-state"] == {
        "title": "Bé Na · Toán",
        "subtitle": "14:00 · P.101",
        "countdownToMs": int(CLASS_START.timestamp() * 1000),
    }
    assert aps["attributes"] == {"name": f"class:{s.id}:{KEY_DAY}"}
    assert aps["timestamp"] == int(NOW.timestamp())
    assert "alert" in aps and "sound" not in aps["alert"] and "sound" not in aps
    session.expire_all()
    row = (await session.execute(select(LiveActivityToken))).scalar_one()
    assert f"class:{sid}:{KEY_DAY}" in row.sent
    assert await run(NOW + timedelta(minutes=1)) == 0  # không gửi lại
    assert apns.call_count == 1


async def test_not_started_outside_window_vn(session, apns):
    g, (a, b) = await house(session, tokens=False)
    p = await person(session, g)
    await sched(session, g, p, weekday=1, start_time=time(6, 30), end_time=time(7, 30))
    session.add(LiveActivityToken(user_id=a.id, kind="start", token=START_TOK))
    await session.commit()
    now = datetime(2026, 12, 13, 22, 30, tzinfo=UTC)  # 05:30 VN, tiết 06:30 VN
    assert await run(now) == 0
    assert apns.call_count == 0
    assert await run(now + timedelta(minutes=30)) == 1  # 06:00 VN: vào khung


async def test_opt_out_live_activity(session, apns):
    g, a, b, p, s = await setup(session)
    session.add(ReminderPref(user_id=a.id, group_id=g.id, kind="live_activity", person_id=None, enabled=False))
    await session.commit()
    assert await run(NOW) == 0 and apns.call_count == 0
    # tuỳ chọn riêng theo con thắng tuỳ chọn chung
    session.add(ReminderPref(user_id=a.id, group_id=g.id, kind="live_activity", person_id=p.id, enabled=True))
    await session.commit()
    assert await run(NOW) == 1


async def test_inactive_user_gets_no_live_activity(session, apns):
    g, a, b, p, s = await setup(session)
    await session.execute(update(User).where(User.id == a.id).values(is_active=False))
    await session.commit()
    assert await run(NOW) == 0 and apns.call_count == 0


async def test_end_sent_with_update_token_then_deleted(session, apns):
    g, a, b, p, s = await setup(session, start_tok=False, upd_tok=True)
    assert await run(CLASS_START + timedelta(minutes=59)) == 0  # chưa hết tiết
    assert apns.call_count == 0
    now = CLASS_START + timedelta(hours=1, minutes=1)
    assert await run(now) == 1
    [(tok, body)] = bodies(apns)
    assert tok == UPD_TOK and body["aps"]["event"] == "end"
    assert body["aps"]["dismissal-date"] == int(now.timestamp())
    assert body["aps"]["content-state"]["countdownToMs"] == int(CLASS_START.timestamp() * 1000)
    session.expire_all()
    assert (await session.execute(select(LiveActivityToken))).scalars().all() == []
    assert await run(now + timedelta(minutes=1)) == 0


async def test_end_for_deleted_schedule_still_cleans_token(session, apns):
    g, a, b, p, s = await setup(session, start_tok=False, upd_tok=True)
    row = (await session.execute(select(LiveActivityToken))).scalar_one()
    row.activity_key = f"class:999999:{KEY_DAY}"
    await session.commit()
    assert await run(CLASS_START + timedelta(hours=2)) == 1
    session.expire_all()
    assert (await session.execute(select(LiveActivityToken))).scalars().all() == []


@pytest.mark.parametrize("reason", ["BadDeviceToken", "Unregistered", "ExpiredToken", "DeviceTokenNotForTopic"])
async def test_dead_token_deleted(session, apns, reason):
    await setup(session)
    apns.respond(400, json={"reason": reason})
    assert await run(NOW) == 0
    session.expire_all()
    assert (await session.execute(select(LiveActivityToken))).scalars().all() == []


async def test_transient_failure_releases_claim_and_retries(session, apns):
    await setup(session)
    apns.respond(503, json={"reason": "ServiceUnavailable"})
    assert await run(NOW) == 0
    session.expire_all()
    row = (await session.execute(select(LiveActivityToken))).scalar_one()
    assert row.sent == {}
    apns.respond(200)
    assert await run(NOW + timedelta(minutes=1)) == 1


async def test_headers(session, apns):
    await setup(session)
    assert await run(NOW) == 1
    h = apns.calls[0].request.headers
    assert h["apns-push-type"] == "liveactivity"
    assert h["apns-topic"] == f"{BUNDLE}.push-type.liveactivity"
    assert h["apns-priority"] == "10"
    scheme, token = h["authorization"].split(" ", 1)
    assert scheme == "bearer"
    assert jwt.get_unverified_header(token) == {"alg": "ES256", "kid": "KEYID12345", "typ": "JWT"}
    claims = jwt.decode(token, apns.public_key, algorithms=["ES256"], options={"verify_iat": False})
    assert claims["iss"] == "TEAM123456" and abs(claims["iat"] - datetime.now(UTC).timestamp()) < 120


async def test_jwt_cached(apns):
    async with httpx.AsyncClient() as http:
        await apns_send(http, START_TOK, {})
        await apns_send(http, START_TOK, {})
    assert apns.calls[0].request.headers["authorization"] == apns.calls[1].request.headers["authorization"]


async def test_unconfigured_noop(session, monkeypatch, caplog):
    monkeypatch.setattr(settings, "apns_key_path", "")
    monkeypatch.setattr(live_activity, "_warned_unconfigured", False)
    await setup(session)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url__regex=r".*").respond(200)
        with caplog.at_level("INFO"):
            assert await run(NOW) == 0
            assert await run(NOW) == 0
        assert route.call_count == 0
    assert sum("APNs" in r.message for r in caplog.records) == 1
    session.expire_all()
    assert (await session.execute(select(LiveActivityToken))).scalar_one().sent == {}


async def test_two_workers_send_once(session, apns):
    await setup(session)
    results = await asyncio.gather(*(run(NOW) for _ in range(4)))
    assert sum(results) == 1 and apns.call_count == 1


async def test_sent_keys_pruned(session, apns):
    g, a, b, p, s = await setup(session)
    sid = s.id
    row = (await session.execute(select(LiveActivityToken))).scalar_one()
    row.sent = {"class:1:2026-12-01": (NOW - timedelta(days=5)).isoformat(), "class:1:2026-12-13": (NOW - timedelta(days=1)).isoformat()}
    await session.commit()
    assert await run(NOW) == 1
    session.expire_all()
    keys = set((await session.execute(select(LiveActivityToken.sent))).scalar_one())
    assert keys == {"class:1:2026-12-13", f"class:{sid}:{KEY_DAY}"}


def test_activity_key():
    from app.services.occurrences import Occurrence

    occ = Occurrence(7, 1, "Toán", None, date(2026, 12, 14), CLASS_START, CLASS_START, 15)
    assert activity_key(occ) == "class:7:2026-12-14"


# ---- API ----
async def test_put_tokens_upsert_validate_and_move(client, session):
    u1, h1 = await authed(client, session)
    u2, h2 = await authed(client, session)
    u1_id, u2_id = u1.id, u2.id
    url = f"{API}/live-activity/tokens"
    r = await client.put(url, json={"kind": "start", "token": START_TOK}, headers=h1)
    assert r.status_code == 204, r.text
    r = await client.put(url, json={"kind": "start", "token": START_TOK}, headers=h2)  # đổi chủ
    assert r.status_code == 204
    session.expire_all()
    rows = (await session.execute(select(LiveActivityToken))).scalars().all()
    assert [(x.user_id, x.kind, x.activity_key) for x in rows] == [(u2_id, "start", None)]
    key = "class:5:2026-12-14"
    assert (await client.put(url, json={"kind": "update", "token": UPD_TOK, "activity_key": key}, headers=h2)).status_code == 204
    session.expire_all()
    upd = (await session.execute(select(LiveActivityToken).where(LiveActivityToken.token == UPD_TOK))).scalar_one()
    assert upd.activity_key == key
    # DELETE chỉ xoá token của mình
    assert (await client.delete(f"{url}/{UPD_TOK}", headers=h1)).status_code == 204
    session.expire_all()
    assert len((await session.execute(select(LiveActivityToken))).scalars().all()) == 2
    assert (await client.delete(f"{url}/{UPD_TOK}", headers=h2)).status_code == 204
    assert u1_id != u2_id


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "start", "token": "ab" * 5},  # quá ngắn
        {"kind": "start", "token": "ab" * 101},  # quá dài (202)
        {"kind": "start", "token": "zz" * 20},  # không phải hex
        {"kind": "update", "token": UPD_TOK},  # thiếu activity_key
        {"kind": "update", "token": UPD_TOK, "activity_key": "class:5:2026-13-45"},
        {"kind": "update", "token": UPD_TOK, "activity_key": "anniv:5:2026-12-14"},
        {"kind": "start", "token": START_TOK, "activity_key": "class:5:2026-12-14"},
        {"kind": "other", "token": START_TOK},
    ],
)
async def test_put_tokens_422(client, session, body):
    _, h = await authed(client, session)
    r = await client.put(f"{API}/live-activity/tokens", json=body, headers=h)
    assert r.status_code == 422, r.text
    assert (await session.execute(select(LiveActivityToken))).scalars().all() == []


async def test_put_tokens_requires_auth(client):
    assert (await client.put(f"{API}/live-activity/tokens", json={"kind": "start", "token": START_TOK})).status_code == 401


async def test_run_once_includes_live_activities(session, apns):
    from app.notify.push import FakePushProvider
    from app.worker import run_once

    await setup(session)
    async with httpx.AsyncClient() as http:
        out = await run_once(NOW, push=FakePushProvider(), http=http)
    assert out["live_activities"] == 1 and apns.call_count == 1
