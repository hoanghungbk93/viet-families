"""Worker: mỗi 60 giây chạy các việc nền, mỗi việc một session và một try/except riêng.

Chạy: `python -m app.worker`. Có thể chạy nhiều bản song song: email dùng SKIP LOCKED,
nhắc nhở dùng reminder_deliveries nên không gửi trùng.
"""

import asyncio
import json
import logging
import sys
from collections.abc import Awaitable, Callable
from datetime import datetime

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import SessionLocal
from app.core.timeutil import now_utc
from app.notify.push import ExpoPushProvider, PushProvider
from app.services.email import EmailSender, get_sender, send_due_emails
from app.services.live_activity import run_live_activities
from app.services.reminders import run_reminders

INTERVAL_SECONDS = 60

log = logging.getLogger("app.worker")


def _log(**fields) -> None:
    log.info(json.dumps(fields, ensure_ascii=False, default=str))


async def _job(name: str, fn: Callable[[AsyncSession], Awaitable[int]]) -> int | None:
    try:
        async with SessionLocal() as session:
            n = await fn(session)
        _log(job=name, ok=True, count=n)
        return n
    except Exception as exc:
        log.error(json.dumps({"job": name, "ok": False, "error": repr(exc)}, ensure_ascii=False), exc_info=True)
        return None


def new_apns_client() -> httpx.AsyncClient:
    """APNs production chỉ nhận HTTP/2."""
    return httpx.AsyncClient(http2=True, timeout=15)


async def run_once(
    now: datetime | None = None,
    push: PushProvider | None = None,
    sender: EmailSender | None = None,
    http: httpx.AsyncClient | None = None,
) -> dict[str, int | None]:
    """Một vòng. Trả số việc xong của từng job (None nếu job lỗi). `http`: client APNs dùng chung giữa các vòng."""
    now = now or now_utc()
    push = push or ExpoPushProvider()
    own_http = http is None
    http = http or new_apns_client()
    try:
        return {
            "emails": await _job("send_due_emails", lambda s: send_due_emails(s, sender or get_sender())),
            "reminders": await _job("run_reminders", lambda s: run_reminders(s, push, now)),
            "live_activities": await _job("run_live_activities", lambda s: run_live_activities(s, http, now)),
        }
    finally:
        if own_http:
            await http.aclose()


async def main(max_loops: int | None = None, interval: float = INTERVAL_SECONDS) -> None:
    n = 0
    async with new_apns_client() as http:
        while max_loops is None or n < max_loops:
            started = asyncio.get_running_loop().time()
            await run_once(http=http)
            n += 1
            if max_loops is None or n < max_loops:
                await asyncio.sleep(max(0.0, interval - (asyncio.get_running_loop().time() - started)))


if __name__ == "__main__":
    logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="%(message)s")
    asyncio.run(main())
