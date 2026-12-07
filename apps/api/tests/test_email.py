import asyncio
from datetime import timedelta

from sqlalchemy import func, select, update

from app.core.db import SessionLocal
from app.models import EmailOutbox
from app.models.base import utcnow
from app.services import email_templates
from app.services.email import MAX_ATTEMPTS, MockEmailSender, enqueue_email, send_due_emails
from tests.factories import recent_emails


async def _queue(n: int) -> None:
    async with SessionLocal() as s:
        for i in range(n):
            enqueue_email(s, f"u{i}@mail.com", "Tiêu đề", f"Nội dung {i}")
        await s.commit()


async def _rows() -> list[EmailOutbox]:
    async with SessionLocal() as s:
        return list((await s.execute(select(EmailOutbox).order_by(EmailOutbox.id))).scalars())


class SlowSender:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send(self, to: str, subject: str, body: str) -> None:
        await asyncio.sleep(0.05)
        self.sent.append(to)


class FailingSender:
    def __init__(self) -> None:
        self.calls = 0

    async def send(self, to: str, subject: str, body: str) -> None:
        self.calls += 1
        raise RuntimeError("smtp hỏng")


async def test_send_due_emails_skip_locked_no_double_send():
    await _queue(6)
    sender = SlowSender()
    async with SessionLocal() as s1, SessionLocal() as s2:
        a, b = await asyncio.gather(send_due_emails(s1, sender), send_due_emails(s2, sender))
    assert a + b == 6
    assert sorted(sender.sent) == sorted(f"u{i}@mail.com" for i in range(6))
    assert all(r.sent_at is not None for r in await _rows())


async def test_failed_send_retries_with_backoff():
    await _queue(1)
    sender = FailingSender()
    async with SessionLocal() as s:
        for attempt, wait_min in enumerate([1, 5, 30, 30], start=1):
            before = utcnow()
            assert await send_due_emails(s, sender) == 0
            (row,) = await _rows()
            assert row.attempts == attempt
            assert row.sent_at is None and row.failed_at is None
            assert row.body == "Nội dung 0"
            assert "smtp hỏng" in row.last_error
            assert before + timedelta(minutes=wait_min) <= row.next_attempt_at
            assert row.next_attempt_at <= utcnow() + timedelta(minutes=wait_min)

            # Chưa tới hạn thì không thử lại.
            assert await send_due_emails(s, sender) == 0
            assert sender.calls == attempt
            await s.execute(update(EmailOutbox).values(next_attempt_at=func.now() - timedelta(seconds=1)))
            await s.commit()

        # Lần thứ 5 hỏng: bỏ hẳn, xoá nội dung, không thử nữa.
        assert await send_due_emails(s, sender) == 0
        (row,) = await _rows()
        assert row.attempts == MAX_ATTEMPTS == 5
        assert row.failed_at is not None
        assert row.body is None
        await s.execute(update(EmailOutbox).values(next_attempt_at=func.now() - timedelta(seconds=1)))
        await s.commit()
        assert await send_due_emails(s, sender) == 0
        assert sender.calls == 5


async def test_sent_row_body_cleared():
    subject, body = email_templates.verify_email("123456")
    async with SessionLocal() as s:
        enqueue_email(s, "an@mail.com", subject, body)
        await s.commit()
        assert await send_due_emails(s, MockEmailSender()) == 1
    (row,) = await _rows()
    assert row.sent_at is not None
    assert row.body is None
    (mail,) = await recent_emails()
    assert mail["to"] == "an@mail.com" and "123456" in mail["body"]


async def test_old_sent_rows_purged():
    await _queue(2)
    async with SessionLocal() as s:
        assert await send_due_emails(s, MockEmailSender()) == 2
        first = (await _rows())[0]
        await s.execute(
            update(EmailOutbox)
            .where(EmailOutbox.id == first.id)
            .values(sent_at=func.now() - timedelta(days=1, seconds=1))
        )
        await s.commit()
        await send_due_emails(s, MockEmailSender())
    assert [r.to_email for r in await _rows()] == ["u1@mail.com"]


async def test_mock_sender_keeps_50():
    sender = MockEmailSender()
    for i in range(55):
        await sender.send(f"u{i}@mail.com", "s", "b")
    mails = await recent_emails()
    assert len(mails) == 50
    assert mails[0]["to"] == "u54@mail.com"


def test_templates_vietnamese_with_expiry():
    for fn in (email_templates.verify_email, email_templates.reset_password):
        subject, body = fn("654321")
        assert subject
        assert "654321" not in subject  # subject còn lưu trong outbox sau khi gửi
        assert "654321" in body
        assert "10 phút" in body
