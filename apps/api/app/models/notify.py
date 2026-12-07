from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Timestamped, utcnow


class EmailOutbox(Timestamped, Base):
    """Thư chờ gửi. Gửi xong (hoặc bỏ cuộc) thì xoá body vì body có thể chứa mã OTP."""

    __tablename__ = "email_outbox"
    __table_args__ = (
        Index(
            "ix_email_outbox_due",
            "next_attempt_at",
            postgresql_where=text("sent_at IS NULL AND failed_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    to_email: Mapped[str] = mapped_column(String(320), nullable=False)
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"), nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    last_error: Mapped[str | None] = mapped_column(String(500))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DeviceToken(Base):
    __tablename__ = "device_tokens"
    __table_args__ = (CheckConstraint("platform IN ('ios','android')", name="platform"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    platform: Mapped[str] = mapped_column(String(10), nullable=False)
    expo_token: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ReminderPref(Base):
    __tablename__ = "reminder_prefs"
    __table_args__ = (
        UniqueConstraint("user_id", "kind", "person_id", name="uq_reminder_prefs_user_kind_person", postgresql_nulls_not_distinct=True),
        CheckConstraint("kind IN ('class','anniversary','live_activity')", name="kind"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    person_id: Mapped[int | None] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)


class ReminderDelivery(Base):
    """Mỗi dòng là một lời nhắc đã giao cho một người; unique để worker chạy song song không gửi trùng."""

    __tablename__ = "reminder_deliveries"
    __table_args__ = (
        UniqueConstraint("user_id", "kind", "ref_id", "occurs_on", "milestone", name="uq_reminder_deliveries_key"),
        Index("ix_reminder_deliveries_occurs_on", "occurs_on"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # 'class' | 'anniversary'
    ref_id: Mapped[int] = mapped_column(BigInteger, nullable=False)  # schedule_id hoặc person_id
    occurs_on: Mapped[date] = mapped_column(Date, nullable=False)
    milestone: Mapped[str] = mapped_column(String(10), nullable=False)  # 'class' | 'd7' | 'd1' | 'd0'
    sent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=text("now()"), nullable=False
    )


class LiveActivityToken(Base):
    """Token APNs Live Activity. 'start' = push-to-start của máy (một cái); 'update' = token của từng thẻ đang chạy.

    `sent` (chỉ ở token start): {activity_key: ISO giờ gửi}, dùng để chỉ bật mỗi thẻ một lần.
    """

    __tablename__ = "live_activity_tokens"
    __table_args__ = (CheckConstraint("kind IN ('start','update')", name="kind"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    token: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    activity_key: Mapped[str | None] = mapped_column(String(100))
    sent: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
