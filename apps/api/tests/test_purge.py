import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select, text

from app.models import RefreshToken, ReminderDelivery
from app.services.purge import purge_stale
from tests.factories import make_user

NOW = datetime(2026, 12, 14, 3, 0, tzinfo=UTC)  # 10:00 VN, hôm nay VN = 14/12/2026


def _token(user_id: int, name: str, *, expires: datetime, revoked: datetime | None = None, family=None) -> RefreshToken:
    return RefreshToken(
        user_id=user_id,
        token_hash=name.ljust(64, "0"),
        family_id=family or uuid.uuid4(),
        expires_at=expires,
        revoked_at=revoked,
    )


async def test_purge_refresh_tokens(session):
    u = await make_user(session)
    fam = uuid.uuid4()
    live = _token(u.id, "live", expires=NOW + timedelta(days=20), family=fam)
    just_expired = _token(u.id, "jexp", expires=NOW - timedelta(hours=12))  # hết hạn chưa quá 1 ngày: giữ
    expired = _token(u.id, "exp", expires=NOW - timedelta(days=2))
    recent_revoked = _token(u.id, "rrev", expires=NOW + timedelta(days=5), revoked=NOW - timedelta(seconds=5), family=fam)
    old_revoked = _token(u.id, "orev", expires=NOW + timedelta(days=1), revoked=NOW - timedelta(days=31), family=fam)
    session.add_all([live, just_expired, expired, recent_revoked, old_revoked])
    await session.flush()
    old_revoked.replaced_by_id = recent_revoked.id
    recent_revoked.replaced_by_id = live.id
    await session.commit()

    assert await purge_stale(session, NOW) == 2
    left = set((await session.execute(select(RefreshToken.token_hash))).scalars())
    assert {h.rstrip("0") for h in left} == {"live", "jexp", "rrev"}


async def test_purge_deletes_token_still_referenced_by_replaced_by(session):
    """Xoá dòng đang được dòng khác trỏ tới qua replaced_by_id: FK SET NULL, không lỗi."""
    u = await make_user(session)
    old = _token(u.id, "old", expires=NOW + timedelta(days=5), revoked=NOW - timedelta(seconds=3))
    target = _token(u.id, "tgt", expires=NOW - timedelta(days=3))
    session.add_all([old, target])
    await session.flush()
    old.replaced_by_id = target.id
    await session.commit()
    assert await purge_stale(session, NOW) == 1
    row = (await session.execute(select(RefreshToken).execution_options(populate_existing=True))).scalar_one()
    assert row.token_hash.startswith("old") and row.replaced_by_id is None


async def test_purge_old_reminder_deliveries(session):
    u = await make_user(session)
    today = date(2026, 12, 14)
    for i, d in enumerate((today - timedelta(days=61), today - timedelta(days=60), today, today + timedelta(days=7))):
        session.add(ReminderDelivery(user_id=u.id, kind="class", ref_id=i + 1, occurs_on=d, milestone="class"))
    await session.commit()
    assert await purge_stale(session, NOW) == 1
    left = sorted((await session.execute(select(ReminderDelivery.occurs_on))).scalars())
    assert left == [today - timedelta(days=60), today, today + timedelta(days=7)]


async def test_purge_batches(session, monkeypatch):
    import app.services.purge as purge

    monkeypatch.setattr(purge, "BATCH", 2)
    u = await make_user(session)
    for i in range(5):
        session.add(_token(u.id, f"e{i}", expires=NOW - timedelta(days=3)))
    await session.commit()
    assert await purge_stale(session, NOW) == 5
    assert (await session.execute(select(RefreshToken.id))).first() is None


async def test_fk_and_lookup_indexes_exist(session):
    rows = (await session.execute(text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'"))).scalars()
    names = set(rows)
    for idx in (
        "ix_refresh_tokens_replaced_by_id",
        "ix_expenses_created_by",
        "ix_invites_created_by",
        "ix_groups_created_by",
        "ix_people_linked_user_id",
        "ix_audit_log_at",
    ):
        assert idx in names, idx
    assert "ix_memberships_group_id" not in names  # uq_memberships_group_user (group_id, user_id) đã phủ


async def test_purge_audit_older_than_a_year(session):
    from app.models import AuditLog

    for i, age in enumerate((timedelta(days=366), timedelta(days=364))):
        session.add(AuditLog(actor_id=None, action="expense.create", target_type="expense", target_id=i + 1, data={}, at=NOW - age))
    await session.commit()
    assert await purge_stale(session, NOW) == 1
    assert (await session.execute(select(AuditLog.target_id))).scalars().all() == [2]
