import asyncio
from datetime import timedelta

from sqlalchemy import select, update

from app.models import Invite
from app.models.base import utcnow
from app.services import households as svc
from tests.factories import make_user
from tests.test_households import authed, create, invite, join


def test_code_alphabet_and_length():
    for _ in range(200):
        code = svc.new_invite_code()
        assert len(code) == 8 and set(code) <= set("ABCDEFGHJKMNPQRSTUVWXYZ23456789")


async def test_code_returned_once_and_stored_hashed(client, session):
    _, ho = await authed(client, session)
    await create(client, ho)
    code = await invite(client, ho)
    row = (await session.execute(select(Invite))).scalar_one()
    assert row.code_hash != code and code not in row.code_hash
    listing = (await client.get("/api/v1/households/me/invites", headers=ho)).json()
    assert len(listing) == 1 and "code" not in listing[0] and "code_hash" not in listing[0]
    assert abs((row.expires_at - utcnow()) - timedelta(days=7)) < timedelta(minutes=1)


async def test_join_with_code_case_insensitive_and_spaces(client, session):
    _, ho = await authed(client, session)
    _, hm = await authed(client, session)
    await create(client, ho)
    await invite(client, ho)
    row = (await session.execute(select(Invite))).scalar_one()
    row.code_hash = svc.hash_invite_code("ABCD2345")
    await session.commit()
    r = await join(client, hm, " abcd 2345 ")
    assert r.status_code == 200
    assert {m["role"] for m in r.json()["members"]} == {"owner", "member"}
    assert r.json()["my_role"] == "member"


async def test_join_expired_revoked_or_full_code(client, session):
    _, ho = await authed(client, session)
    await create(client, ho)
    c_exp, c_rev, c_full = await invite(client, ho), await invite(client, ho), await invite(client, ho, max_uses=1)
    ids = {h: i for i, h in enumerate([c_exp, c_rev, c_full])}
    rows = (await session.execute(select(Invite).order_by(Invite.id))).scalars().all()
    rows[0].expires_at = utcnow() - timedelta(seconds=1)
    rows[2].used_count = 1
    await session.commit()
    inv_id = rows[1].id
    assert (await client.delete(f"/api/v1/households/me/invites/{inv_id}", headers=ho)).status_code == 204
    messages = set()
    for code in (c_exp, c_rev, c_full, "ZZZZZZZZ"):
        _, hu = await authed(client, session)
        r = await join(client, hu, code)
        assert (r.status_code, r.json()["error"]["code"]) == (400, "invite_invalid")
        messages.add(r.json()["error"]["message"])
    assert len(messages) == 1
    assert ids  # silence unused


async def test_join_while_in_household_rejected(client, session):
    _, ho = await authed(client, session)
    _, hm = await authed(client, session)
    await create(client, ho)
    await create(client, hm, "Nhà khác")
    r = await join(client, hm, await invite(client, ho))
    assert (r.status_code, r.json()["error"]["code"]) == (409, "already_in_household")


async def test_revoke_other_household_invite_404(client, session):
    _, h1 = await authed(client, session)
    _, h2 = await authed(client, session)
    await create(client, h1)
    await create(client, h2, "Nhà khác")
    await invite(client, h1)
    inv_id = (await session.execute(select(Invite.id))).scalar_one()
    assert (await client.delete(f"/api/v1/households/me/invites/{inv_id}", headers=h2)).status_code == 404


async def test_last_invite_use_race(client, session, monkeypatch):
    _, ho = await authed(client, session)
    await create(client, ho)
    code = await invite(client, ho, max_uses=1)
    users = [await authed(client, session) for _ in range(2)]

    real = svc._load_invite_locked

    async def slow(s, invite_id):
        inv = await real(s, invite_id)
        await asyncio.sleep(0.3)  # nới cửa sổ giữa lúc đọc used_count và lúc ghi
        return inv

    monkeypatch.setattr(svc, "_load_invite_locked", slow)
    rs = await asyncio.gather(*[join(client, h, code) for _, h in users])
    assert sorted(r.status_code for r in rs) == [200, 400]
    session.expire_all()
    assert (await session.execute(select(Invite.used_count))).scalar_one() == 1
    from app.models import Membership

    assert len((await session.execute(select(Membership))).scalars().all()) == 2


async def test_same_user_double_join_gets_one_membership(client, session):
    _, ho = await authed(client, session)
    await create(client, ho)
    code = await invite(client, ho)
    _, hu = await authed(client, session)
    rs = await asyncio.gather(*[join(client, hu, code) for _ in range(3)])
    assert sorted(r.status_code for r in rs) == [200, 409, 409]
    session.expire_all()
    assert (await session.execute(select(Invite.used_count))).scalar_one() == 1


async def test_join_rate_limited_after_10_attempts(client, session):
    _, hu = await authed(client, session)
    for _ in range(10):
        assert (await join(client, hu, "ZZZZZZZZ")).status_code == 400
    r = await join(client, hu, "ZZZZZZZZ")
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
