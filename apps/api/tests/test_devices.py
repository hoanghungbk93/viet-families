from sqlalchemy import select

from app.models import DeviceToken, ReminderPref
from tests.factories import login, make_user
from tests.test_households import authed, create
from tests.test_people import add, code, home

API = "/api/v1"
TOK = "ExponentPushToken[abc123]"


async def test_device_upsert_and_delete(client, session):
    user, h = await authed(client, session)
    r = await client.put(f"{API}/devices", json={"platform": "ios", "expo_token": TOK}, headers=h)
    assert r.status_code == 204, r.text
    r = await client.put(f"{API}/devices", json={"platform": "android", "expo_token": TOK}, headers=h)
    assert r.status_code == 204
    rows = (await session.execute(select(DeviceToken))).scalars().all()
    assert [(d.user_id, d.platform, d.expo_token) for d in rows] == [(user.id, "android", TOK)]
    assert (await client.delete(f"{API}/devices/{TOK}", headers=h)).status_code == 204
    session.expire_all()
    assert (await session.execute(select(DeviceToken))).scalars().all() == []


async def test_device_token_moves_between_users(client, session):
    u1, h1 = await authed(client, session)
    u2, h2 = await authed(client, session)
    u2_id = u2.id
    await client.put(f"{API}/devices", json={"platform": "ios", "expo_token": TOK}, headers=h1)
    await client.put(f"{API}/devices", json={"platform": "ios", "expo_token": TOK}, headers=h2)
    session.expire_all()
    rows = (await session.execute(select(DeviceToken))).scalars().all()
    assert [d.user_id for d in rows] == [u2_id]
    # user 1 xoá token không còn của mình: không đụng token của user 2
    assert (await client.delete(f"{API}/devices/{TOK}", headers=h1)).status_code == 204
    session.expire_all()
    assert len((await session.execute(select(DeviceToken))).scalars().all()) == 1


async def test_device_validation(client, session):
    _, h = await authed(client, session)
    for bad in ("abc", "ExponentPushToken[]", "ExponentPushToken[x", f"ExpoPushToken[{'a' * 200}]", "xExponentPushToken[a]"):
        r = await client.put(f"{API}/devices", json={"platform": "ios", "expo_token": bad}, headers=h)
        assert r.status_code == 422, bad
    r = await client.put(f"{API}/devices", json={"platform": "web", "expo_token": TOK}, headers=h)
    assert r.status_code == 422
    ok = await client.put(f"{API}/devices", json={"platform": "ios", "expo_token": "ExpoPushToken[zz-1_]"}, headers=h)
    assert ok.status_code == 204
    assert (await client.put(f"{API}/devices", json={"platform": "ios", "expo_token": TOK})).status_code == 401


async def test_reminder_prefs_upsert_and_scope(client, session):
    user, h = await home(client, session)
    pid = (await add(client, h, "Bé Na"))["id"]
    assert (await client.get(f"{API}/reminder-prefs", headers=h)).json() == []
    for enabled in (False, True, False):
        r = await client.put(f"{API}/reminder-prefs", json={"kind": "class", "person_id": pid, "enabled": enabled}, headers=h)
        assert r.status_code == 200, r.text
    r = await client.put(f"{API}/reminder-prefs", json={"kind": "anniversary", "person_id": None, "enabled": False}, headers=h)
    assert r.status_code == 200
    r = await client.put(f"{API}/reminder-prefs", json={"kind": "anniversary", "person_id": None, "enabled": True}, headers=h)
    session.expire_all()
    rows = (await session.execute(select(ReminderPref).order_by(ReminderPref.id))).scalars().all()
    assert [(p.kind, p.person_id, p.enabled) for p in rows] == [("class", pid, False), ("anniversary", None, True)]
    got = (await client.get(f"{API}/reminder-prefs", headers=h)).json()
    assert {(g["kind"], g["person_id"], g["enabled"]) for g in got} == {("class", pid, False), ("anniversary", None, True)}
    # người của Nhà khác: 404; kind lạ: 422
    _, h2 = await home(client, session)
    other = (await add(client, h2, "Người lạ"))["id"]
    r = await client.put(f"{API}/reminder-prefs", json={"kind": "class", "person_id": other, "enabled": False}, headers=h)
    assert r.status_code == 404
    r = await client.put(f"{API}/reminder-prefs", json={"kind": "spam", "person_id": None, "enabled": False}, headers=h)
    assert r.status_code == 422
    # user chưa có Nhà
    u3 = await make_user(session)
    t = await login(client, u3.email)
    r = await client.put(
        f"{API}/reminder-prefs", json={"kind": "class", "person_id": None, "enabled": False},
        headers={"Authorization": f"Bearer {t.access_token}"},
    )
    assert r.status_code == 404
