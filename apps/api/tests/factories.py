import itertools
import json
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.db import SessionLocal
from app.core.redis import redis_client
from app.main import app
from app.models import User
from app.models.base import utcnow
from app.schemas.auth import TokenPair
from app.services.email import RECENT_KEY, MockEmailSender, send_due_emails

DEFAULT_PASSWORD = "mat-khau-du-dai-1"
_seq = itertools.count(1)


async def make_user(
    session: AsyncSession,
    email: str | None = None,
    password: str = DEFAULT_PASSWORD,
    role: str = "user",
    verified: bool = True,
    display_name: str | None = None,
) -> User:
    n = next(_seq)
    user = User(
        email=security.normalize_email(email or f"user{n}@mail.com"),
        password_hash=await security.hash_password_async(password),
        display_name=display_name or f"Người dùng {n}",
        role=role,
        email_verified_at=utcnow() if verified else None,
    )
    session.add(user)
    await session.commit()
    return user


async def login(client: AsyncClient, email: str, password: str = DEFAULT_PASSWORD) -> TokenPair:
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return TokenPair(**r.json())


@asynccontextmanager
async def client_at(ip: str) -> AsyncIterator[AsyncClient]:
    """Client có địa chỉ peer cố định (ASGI scope["client"]), để thử khoá theo IP."""
    transport = ASGITransport(app=app, client=(ip, 40000))
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def deliver_emails() -> int:
    async with SessionLocal() as s:
        return await send_due_emails(s, MockEmailSender())


async def recent_emails() -> list[dict]:
    return [json.loads(x) for x in await redis_client.lrange(RECENT_KEY, 0, -1)]


async def latest_code(email: str) -> str:
    """Gửi các thư đang chờ qua MockEmailSender rồi lấy mã 6 số mới nhất gửi tới email."""
    await deliver_emails()
    for mail in await recent_emails():  # mới nhất đứng đầu
        if mail["to"] == email:
            return re.search(r"\b(\d{6})\b", mail["body"]).group(1)
    raise AssertionError(f"không có thư nào gửi tới {email}")
