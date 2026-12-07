"""Email outbox: xếp thư trong transaction của request, worker gửi sau với thử lại."""

import json
import logging
import smtplib
import time
from datetime import timedelta
from email.message import EmailMessage
from typing import Protocol

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.redis import redis_client
from app.models.base import utcnow
from app.models.notify import EmailOutbox

log = logging.getLogger("app.email")

RECENT_KEY = "email:recent"
RECENT_KEEP = 50
MAX_ATTEMPTS = 5
BACKOFF_MINUTES = (1, 5, 30)  # sau lần hỏng thứ 1, 2, từ lần 3 trở đi
KEEP_DONE = timedelta(days=1)
BATCH = 100
SMTP_TIMEOUT = 30


class EmailSender(Protocol):
    async def send(self, to: str, subject: str, body: str) -> None: ...


class MockEmailSender:
    """Giữ 50 thư gần nhất ở Redis để dev/test đọc mã. Config chặn dùng ở prod."""

    async def send(self, to: str, subject: str, body: str) -> None:
        log.info("mock email to %s: %s", to, subject)
        item = json.dumps({"to": to, "subject": subject, "body": body, "at": int(time.time())}, ensure_ascii=False)
        async with redis_client.pipeline(transaction=True) as pipe:
            await pipe.lpush(RECENT_KEY, item).ltrim(RECENT_KEY, 0, RECENT_KEEP - 1).execute()


class SmtpEmailSender:
    def _send_sync(self, msg: EmailMessage) -> None:
        if settings.smtp_port == 465:
            server: smtplib.SMTP = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=SMTP_TIMEOUT)
        else:
            server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=SMTP_TIMEOUT)
        with server:
            if settings.smtp_port != 465:
                server.starttls()
            if settings.smtp_user:
                server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(msg)

    async def send(self, to: str, subject: str, body: str) -> None:
        msg = EmailMessage()
        msg["From"] = settings.email_from
        msg["To"] = to
        msg["Subject"] = subject
        msg.set_content(body)
        await run_in_threadpool(self._send_sync, msg)


def get_sender() -> EmailSender:
    if settings.email_provider == "mock":
        return MockEmailSender()
    if settings.email_provider == "smtp":
        return SmtpEmailSender()
    raise RuntimeError(f"email_provider '{settings.email_provider}' chưa được hỗ trợ")


def enqueue_email(session: AsyncSession, to: str, subject: str, body: str) -> None:
    """Chỉ session.add; caller commit cùng transaction với hành động sinh ra thư."""
    session.add(EmailOutbox(to_email=to, subject=subject, body=body))


def _backoff(attempts: int) -> timedelta:
    return timedelta(minutes=BACKOFF_MINUTES[min(attempts, len(BACKOFF_MINUTES)) - 1])


async def send_due_emails(session: AsyncSession, sender: EmailSender) -> int:
    """Gửi thư tới hạn, mỗi thư một transaction (FOR UPDATE SKIP LOCKED) để nhiều worker
    chạy song song không gửi trùng. Trả về số thư gửi thành công."""
    sent = 0
    for _ in range(BATCH):
        row = (
            await session.execute(
                select(EmailOutbox)
                .where(
                    EmailOutbox.sent_at.is_(None),
                    EmailOutbox.failed_at.is_(None),
                    EmailOutbox.next_attempt_at <= utcnow(),
                )
                .order_by(EmailOutbox.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
        ).scalar_one_or_none()
        if row is None:
            break
        row.attempts += 1
        try:
            await sender.send(row.to_email, row.subject, row.body or "")
        except Exception as exc:
            row.last_error = repr(exc)[:500]
            if row.attempts >= MAX_ATTEMPTS:
                row.failed_at = utcnow()
                row.body = None
                log.error("email %s to %s: bỏ sau %d lần: %r", row.id, row.to_email, row.attempts, exc)
            else:
                row.next_attempt_at = utcnow() + _backoff(row.attempts)
                log.warning("email %s to %s: lần %d hỏng: %r", row.id, row.to_email, row.attempts, exc)
        else:
            row.sent_at = utcnow()
            row.body = None
            sent += 1
        await session.commit()

    cutoff = utcnow() - KEEP_DONE
    await session.execute(
        delete(EmailOutbox).where(or_(EmailOutbox.sent_at < cutoff, EmailOutbox.failed_at < cutoff))
    )
    await session.commit()
    return sent
