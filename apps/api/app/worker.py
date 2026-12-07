"""Worker: gửi email mỗi 5 giây; mỗi 60 giây chạy nhắc nhở, Live Activity, dọn dữ liệu cũ.
Hai nhịp chạy song song (vòng chậm không làm trễ thư OTP); mỗi việc một session và một try/except riêng.

Chạy: `python -m app.worker`. Có thể chạy nhiều bản song song: email dùng SKIP LOCKED,
nhắc nhở dùng reminder_deliveries nên không gửi trùng, dọn dữ liệu dùng SKIP LOCKED.
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import SessionLocal
from app.core.logging import configure_logging
from app.core.timeutil import now_utc
from app.notify.push import ExpoPushProvider, PushProvider
from app.services.email import EmailSender, get_sender, send_due_emails
from app.services.live_activity import run_live_activities
from app.services.purge import purge_stale
from app.services.reminders import run_reminders

INTERVAL_SECONDS = 60
EMAIL_INTERVAL_SECONDS = 5

log = logging.getLogger("app.worker")


def _log(**fields) -> None:
    log.info(json.dumps(fields, ensure_ascii=False, default=str))


async def _job(name: str, fn: Callable[[AsyncSession], Awaitable[int]], log_idle: bool = True) -> int | None:
    try:
        async with SessionLocal() as session:
            n = await fn(session)
        if n or log_idle:  # nhịp email 5 giây: không ghi log khi không có thư
            _log(job=name, ok=True, count=n)
        return n
    except Exception as exc:
        log.error(json.dumps({"job": name, "ok": False, "error": repr(exc)}, ensure_ascii=False), exc_info=True)
        return None


def new_apns_client() -> httpx.AsyncClient:
    """APNs production chỉ nhận HTTP/2."""
    return httpx.AsyncClient(http2=True, timeout=15)


async def run_emails(sender: EmailSender | None = None) -> int | None:
    return await _job("send_due_emails", lambda s: send_due_emails(s, sender or get_sender()), log_idle=False)


async def run_jobs(
    now: datetime | None = None, push: PushProvider | None = None, http: httpx.AsyncClient | None = None
) -> dict[str, int | None]:
    """Vòng 60 giây. Trả số việc xong của từng job (None nếu job lỗi). `http`: client APNs dùng chung giữa các vòng."""
    now = now or now_utc()
    push = push or ExpoPushProvider()
    own_http = http is None
    http = http or new_apns_client()
    try:
        return {
            "reminders": await _job("run_reminders", lambda s: run_reminders(s, push, now)),
            "live_activities": await _job("run_live_activities", lambda s: run_live_activities(s, http, now)),
            "purge": await _job("purge_stale", lambda s: purge_stale(s, now)),
        }
    finally:
        if own_http:
            await http.aclose()


async def run_once(
    now: datetime | None = None,
    push: PushProvider | None = None,
    sender: EmailSender | None = None,
    http: httpx.AsyncClient | None = None,
) -> dict[str, int | None]:
    """Chạy mọi việc một lần (test, chạy tay)."""
    return {"emails": await run_emails(sender), **await run_jobs(now, push, http)}


async def _every(interval: float, fn: Callable[[], Awaitable[object]], max_loops: int | None) -> None:
    n = 0
    while max_loops is None or n < max_loops:
        started = asyncio.get_running_loop().time()
        await fn()
        n += 1
        if max_loops is None or n < max_loops:
            await asyncio.sleep(max(0.0, interval - (asyncio.get_running_loop().time() - started)))


async def main(
    max_loops: int | None = None, interval: float = INTERVAL_SECONDS, email_interval: float = EMAIL_INTERVAL_SECONDS
) -> None:
    """`max_loops` (cho test): số vòng của mỗi nhịp."""
    async with new_apns_client() as http:
        await asyncio.gather(
            _every(email_interval, run_emails, max_loops),
            _every(interval, lambda: run_jobs(http=http), max_loops),
        )


def run() -> None:
    configure_logging(settings.env)  # prod: log JSON
    asyncio.run(main())


if __name__ == "__main__":
    run()
