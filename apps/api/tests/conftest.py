import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent


def _load_env_test() -> dict[str, str]:
    path = HERE / ".env.test"
    out: dict[str, str] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


_env = {**_load_env_test(), **{k: v for k, v in os.environ.items() if k.startswith("TEST_")}}
for _k in ("TEST_DATABASE_URL", "TEST_REDIS_URL"):
    if not _env.get(_k):
        pytest.exit(f"Thiếu {_k} (đặt trong apps/api/.env.test)", returncode=2)
_db_name = _env["TEST_DATABASE_URL"].split("?")[0].rsplit("/", 1)[-1]
if not _db_name.endswith("_test"):
    pytest.exit(f"TEST_DATABASE_URL phải trỏ tới DB có tên kết thúc bằng _test (đang là '{_db_name}')", returncode=2)
os.environ["DATABASE_URL"] = _env["TEST_DATABASE_URL"]
os.environ["REDIS_URL"] = _env["TEST_REDIS_URL"]
os.environ["ENV"] = "test"
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-not-for-prod-0123456789abcdef")
os.environ.setdefault("OTP_SECRET", "test-otp-secret-not-for-prod-0123456789abcdef")

from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.db import SessionLocal, engine  # noqa: E402
from app.core.redis import redis_client  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
async def _schema():
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    await engine.dispose()
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=HERE, check=True, env={**os.environ})
    yield
    await engine.dispose()
    await redis_client.aclose()


@pytest.fixture(autouse=True)
async def _clean():
    yield
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    if tables:
        async with engine.begin() as conn:
            await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    await redis_client.flushdb()


@pytest.fixture
async def session():
    async with SessionLocal() as s:
        yield s


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
