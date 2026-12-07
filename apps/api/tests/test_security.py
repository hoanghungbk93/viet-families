from datetime import timedelta

import pytest

from app.core import security
from app.core.errors import AppError
from app.core.security import (
    DUMMY_HASH,
    check_password_policy,
    create_access_token,
    decode_access_token,
    hash_password,
    hash_token,
    new_refresh_token,
    normalize_email,
    verify_password,
)


def test_normalize_email():
    assert normalize_email("  An@Mail.COM ") == "an@mail.com"


@pytest.mark.parametrize("pw", ["abc1234", "password", "12345678"])
def test_policy_rejects(pw):
    with pytest.raises(AppError) as e:
        check_password_policy(pw)
    assert e.value.code == "weak_password"
    assert e.value.status == 422


def test_policy_accepts():
    check_password_policy("lich-hoc-cua-bin-2026")


def test_access_token_roundtrip_and_expiry():
    payload = decode_access_token(create_access_token(7, "admin"))
    assert payload["sub"] == "7"
    assert payload["role"] == "admin"
    expired = security.create_access_token(7, "user", ttl=timedelta(seconds=-5))
    with pytest.raises(AppError) as e:
        decode_access_token(expired)
    assert e.value.code == "token_expired"
    assert e.value.status == 401
    with pytest.raises(AppError) as e:
        decode_access_token("not-a-token")
    assert e.value.code == "invalid_token"


def test_dummy_hash_is_valid_bcrypt():
    assert verify_password("x", DUMMY_HASH) is False


async def test_hash_roundtrip_async():
    h = await security.hash_password_async("lich-hoc-cua-bin-2026")
    assert await security.verify_password_async("lich-hoc-cua-bin-2026", h) is True
    assert await security.verify_password_async("sai", h) is False
    assert hash_password  # sync variant exposed


def test_refresh_token_and_hash():
    a, b = new_refresh_token(), new_refresh_token()
    assert a != b and len(a) >= 43
    assert hash_token(a) == hash_token(a) != hash_token(b)
    assert len(hash_token(a)) == 64


async def test_models_and_helpers_against_postgres(session):
    from sqlalchemy import select
    from sqlalchemy.exc import IntegrityError

    from app.models import AuditLog, User
    from app.services.audit import record_audit
    from app.services.row_lock import lock_rows

    u = User(email="an@mail.com", password_hash=DUMMY_HASH, display_name="An")
    session.add(u)
    await session.commit()
    uid = u.id
    assert u.role == "user" and u.is_active is True
    session.add(User(email="AN@mail.com", password_hash=DUMMY_HASH, display_name="Dup"))
    with pytest.raises(IntegrityError):
        await session.commit()
    await session.rollback()

    record_audit(session, uid, "login", "user", uid, {"ip": "1.2.3.4"})
    await lock_rows(session, User, [uid, uid])
    await session.commit()
    row = (await session.execute(select(AuditLog))).scalar_one()
    assert row.data == {"ip": "1.2.3.4"} and row.actor_id == uid
