from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Timestamped, utcnow


class Person(Timestamped, Base):
    __tablename__ = "people"
    __table_args__ = (
        CheckConstraint("gender IN ('male','female','other')", name="gender"),
        CheckConstraint("death_lunar_day BETWEEN 1 AND 30", name="death_lunar_day"),
        CheckConstraint("death_lunar_month BETWEEN 1 AND 12", name="death_lunar_month"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    gender: Mapped[str | None] = mapped_column(String(10))
    birth_date: Mapped[date | None] = mapped_column(Date)
    is_deceased: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    death_lunar_day: Mapped[int | None] = mapped_column(SmallInteger)
    death_lunar_month: Mapped[int | None] = mapped_column(SmallInteger)
    death_lunar_year: Mapped[int | None] = mapped_column(Integer)
    death_is_leap_month: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    death_solar_date: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    linked_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Relationship(Base):
    __tablename__ = "relationships"
    __table_args__ = (
        UniqueConstraint("kind", "a_person_id", "b_person_id", name="uq_relationships_kind_a_b"),
        CheckConstraint("a_person_id <> b_person_id", name="distinct_people"),
        CheckConstraint("kind IN ('parent_child','spouse')", name="kind"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    a_person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), index=True, nullable=False)
    b_person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), index=True, nullable=False)
