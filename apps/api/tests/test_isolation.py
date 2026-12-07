"""Quét cách ly: không Nhà nào chạm được dữ liệu của Nhà khác qua route /api/v1 có tham số id."""

import re

import pytest
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select

from app.core.config import settings
from app.main import app
from app.models import (
    Expense,
    ExpenseCategory,
    Group,
    Invite,
    Membership,
    Person,
    Relationship,
    Schedule,
    ScheduleException,
)
from tests.test_households import authed, create, invite
from tests.test_people import add, rel

API = "/api/v1"
PARAM = re.compile(r"\{(\w+)\}")

# Route có tham số nhưng không thuộc phạm vi quét: tiền tố bỏ qua và lý do.
SKIPPED_PREFIXES = {
    f"{API}/admin": "chỉ quản trị viên, không có khái niệm Nhà",
    f"{API}/auth": "chưa đăng nhập, không gắn với Nhà nào",
    f"{API}/me": "chỉ tác động tài khoản của chính người gọi",
    f"{API}/devices": "token thiết bị gắn với user gọi, không phải với Nhà",
    f"{API}/live-activity": "token gắn với user gọi, không phải với Nhà",
}

# Bảng mẫu: (METHOD, đường dẫn mẫu) -> (body JSON hợp lệ hoặc None, có If-Match không).
# Body luôn hợp lệ và If-Match luôn khớp phiên bản thật (1) để lý do duy nhất khiến request
# không thành công là quyền sở hữu: nếu route rò rỉ thì nó sẽ trả 2xx/409 chứ không phải 404.
SAMPLES: dict[tuple[str, str], tuple[dict | None, bool]] = {
    ("GET", "/people/{person_id}"): (None, False),
    ("PATCH", "/people/{person_id}"): ({"full_name": "Bị đổi"}, True),
    ("DELETE", "/people/{person_id}"): (None, True),
    ("DELETE", "/relationships/{relationship_id}"): (None, False),
    ("GET", "/schedules/{schedule_id}"): (None, False),
    ("PATCH", "/schedules/{schedule_id}"): ({"title": "Bị đổi"}, True),
    ("DELETE", "/schedules/{schedule_id}"): (None, True),
    ("POST", "/schedules/{schedule_id}/exceptions"): ({"date": "2026-12-21", "kind": "cancel"}, False),
    ("DELETE", "/schedules/{schedule_id}/exceptions/{exception_id}"): (None, False),
    ("PATCH", "/expense-categories/{category_id}"): ({"name": "Bị đổi"}, False),
    ("DELETE", "/expense-categories/{category_id}"): (None, False),
    ("PATCH", "/expenses/{expense_id}"): ({"note": "Bị đổi"}, True),
    ("DELETE", "/expenses/{expense_id}"): (None, True),
    ("DELETE", "/households/me/invites/{invite_id}"): (None, False),
    ("DELETE", "/households/me/members/{user_id}"): (None, False),
    ("POST", "/households/me/members/{user_id}/transfer-owner"): (None, False),
}


def _walk(routes):
    """Đi xuống mọi router được include. Trong bản FastAPI này `app.routes` chứa `_IncludedRouter`
    không có `.path`, nên phải mở bằng `effective_candidates()` để ra tới từng route thật."""
    for r in routes:
        if hasattr(r, "effective_candidates"):
            yield from _walk(r.effective_candidates())
        else:
            yield r


def all_routes() -> set[tuple[str, str]]:
    """Mọi (METHOD, path) dưới /api/v1, kể cả route include_in_schema=False."""
    out = set()
    for r in _walk(app.routes):
        path = getattr(r, "path", None)
        methods = getattr(getattr(r, "original_route", r), "methods", None)
        if path and methods and path.startswith(f"{API}/"):
            out |= {(m, path) for m in methods if m != "HEAD"}
    return out


def test_route_enumeration_matches_openapi():
    walked = all_routes()
    documented = {
        (m.upper(), p)
        for p, ops in app.openapi()["paths"].items()
        if p.startswith(f"{API}/")
        for m in ops
        if m.upper() != "HEAD"
    }
    assert walked, "không đi được route nào"
    assert walked == documented, f"route ẩn khỏi schema hoặc bị bỏ sót: {sorted(walked ^ documented)}"


def _skipped(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in SKIPPED_PREFIXES)


def _id_params(path: str) -> list[str]:
    return PARAM.findall(path)


def test_sample_table_has_no_stale_entries():
    real = {(m, p.removeprefix(API)) for m, p in all_routes()}
    assert set(SAMPLES) <= real, f"bảng mẫu có route không còn tồn tại: {sorted(set(SAMPLES) - real)}"


def _row(obj) -> dict:
    return {c.key: getattr(obj, c.key) for c in sa_inspect(obj).mapper.column_attrs}


MODELS = (Group, Membership, Invite, Person, Relationship, Schedule, ScheduleException, ExpenseCategory, Expense)


async def snapshot(session) -> dict:
    """Toàn bộ dòng (gồm version, updated_at) của mọi bảng dữ liệu Nhà, để so trước và sau."""
    session.expire_all()
    return {
        m.__name__: [_row(o) for o in (await session.execute(select(m).order_by(m.id))).scalars()] for m in MODELS
    }


async def test_every_id_route_isolated(client, session, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_user_per_minute", 100_000)

    # Nhà A có đủ mọi loại tài nguyên.
    a_user, ha = await authed(client, session)
    assert (await create(client, ha, "Nhà A")).status_code == 201
    p1, p2 = (await add(client, ha, "An"))["id"], (await add(client, ha, "Bình"))["id"]
    r = await rel(client, ha, "parent_child", p1, p2)
    assert r.status_code == 201, r.text
    sched = await client.post(
        f"{API}/schedules",
        json={
            "person_id": p2, "title": "Toán", "weekday": 1, "start_time": "14:00",
            "end_time": "15:00", "valid_from": "2026-09-01",
        },
        headers=ha,
    )
    assert sched.status_code == 201, sched.text
    exc = await client.post(
        f"{API}/schedules/{sched.json()['id']}/exceptions", json={"date": "2026-12-14", "kind": "cancel"}, headers=ha
    )
    assert exc.status_code == 201, exc.text
    cat = await client.post(f"{API}/expense-categories", json={"name": "Riêng của A", "icon": "star"}, headers=ha)
    assert cat.status_code == 201, cat.text
    expense = await client.post(
        f"{API}/expenses",
        json={"amount_vnd": 50_000, "category_id": cat.json()["id"], "spent_on": "2026-12-05"},
        headers={**ha, "Idempotency-Key": "iso-1"},
    )
    assert expense.status_code == 201, expense.text
    await invite(client, ha)
    invite_id = (await client.get(f"{API}/households/me/invites", headers=ha)).json()[0]["id"]
    ids = {
        "person_id": p1,
        "relationship_id": r.json()["id"],
        "schedule_id": sched.json()["id"],
        "exception_id": exc.json()["id"],
        "category_id": cat.json()["id"],
        "expense_id": expense.json()["id"],
        "invite_id": invite_id,
        "user_id": a_user.id,
    }

    # B là chủ của Nhà B: các route chỉ-chủ-nhà phải tới được bước kiểm quyền sở hữu.
    _, hb = await authed(client, session)
    assert (await create(client, hb, "Nhà B")).status_code == 201

    before = await snapshot(session)
    checked = []
    for method, path in sorted(all_routes()):
        params = _id_params(path)
        if not params or _skipped(path):
            continue
        sample = SAMPLES.get((method, path.removeprefix(API)))
        assert sample is not None, (
            f"Route {method} {path} có tham số id mà bảng mẫu chưa biết: thêm route mới vào bảng mẫu "
            "(SAMPLES trong tests/test_isolation.py) để quét cách ly Nhà."
        )
        unknown = [p for p in params if p not in ids]
        assert not unknown, f"thêm route mới vào bảng mẫu: chưa có id mẫu cho {unknown} ({method} {path})"
        body, with_if_match = sample
        url = path.format(**{p: ids[p] for p in params})
        headers = {**hb, **({"If-Match": "1"} if with_if_match else {})}
        resp = await client.request(method, url, json=body, headers=headers)
        assert resp.status_code == 404, f"{method} {url} -> {resp.status_code} {resp.text} (phải là 404)"
        checked.append((method, path.removeprefix(API)))

    assert set(checked) == set(SAMPLES), f"mẫu không được dùng: {sorted(set(SAMPLES) - set(checked))}"
    assert await snapshot(session) == before, "dữ liệu Nhà A đã bị thay đổi sau khi quét"
