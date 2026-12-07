from datetime import date, datetime, time
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.timeutil import BoundedDate


def _naive(v: time | None) -> time | None:
    if v is not None and v.tzinfo is not None:
        raise ValueError("Giờ là giờ Việt Nam, không kèm múi giờ")
    return v


def _title(v: str | None) -> str:
    if v is None or not v.strip():
        raise ValueError("Tên môn không được để trống")
    return v.strip()


def check_times_and_range(start_time: time, end_time: time, valid_from: date, valid_to: date | None) -> None:
    if end_time <= start_time:
        raise ValueError("Giờ kết thúc phải sau giờ bắt đầu")
    if valid_to is not None and valid_to < valid_from:
        raise ValueError("valid_to không được trước valid_from")


class ScheduleIn(BaseModel):
    person_id: int = Field(ge=1, le=2**63 - 1)
    title: str = Field(max_length=120)
    location: str | None = Field(default=None, max_length=200)
    weekday: int = Field(ge=1, le=7)
    start_time: time
    end_time: time
    valid_from: BoundedDate
    valid_to: BoundedDate | None = None
    remind_minutes_before: int = Field(default=15, ge=0, le=240)
    _title = field_validator("title")(_title)
    _naive = field_validator("start_time", "end_time")(_naive)

    @model_validator(mode="after")
    def _check(self) -> Self:
        check_times_and_range(self.start_time, self.end_time, self.valid_from, self.valid_to)
        return self


class SchedulePatch(BaseModel):
    """Chỉ các trường có trong body mới đổi. Không đổi người (person_id): xoá lịch rồi tạo lại."""

    title: str | None = Field(default=None, max_length=120)
    location: str | None = Field(default=None, max_length=200)
    weekday: int | None = Field(default=None, ge=1, le=7)
    start_time: time | None = None
    end_time: time | None = None
    valid_from: BoundedDate | None = None
    valid_to: BoundedDate | None = None
    remind_minutes_before: int | None = Field(default=None, ge=0, le=240)
    _naive = field_validator("start_time", "end_time")(_naive)

    @field_validator("title")
    @classmethod
    def _t(cls, v: str | None) -> str:
        return _title(v)

    @field_validator("weekday", "start_time", "end_time", "valid_from", "remind_minutes_before")
    @classmethod
    def _not_null(cls, v):
        if v is None:
            raise ValueError("Không được để null")
        return v


class ExceptionIn(BaseModel):
    date: BoundedDate
    kind: Literal["cancel", "move"]
    new_start: time | None = None
    new_end: time | None = None
    _naive = field_validator("new_start", "new_end")(_naive)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.kind == "cancel":
            if self.new_start is not None or self.new_end is not None:
                raise ValueError("Ngày nghỉ không có giờ mới")
        elif self.new_start is None or self.new_end is None or self.new_end <= self.new_start:
            raise ValueError("Học bù cần giờ bắt đầu và giờ kết thúc, kết thúc phải sau bắt đầu")
        return self


class ExceptionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    date: date
    kind: str
    new_start: time | None
    new_end: time | None


class ScheduleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    person_id: int
    title: str
    location: str | None
    weekday: int
    start_time: time
    end_time: time
    valid_from: date
    valid_to: date | None
    remind_minutes_before: int
    version: int
    exceptions: list[ExceptionOut] = []


class OccurrenceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    schedule_id: int
    person_id: int
    title: str
    location: str | None
    date: date
    start: datetime
    end: datetime
    remind_minutes_before: int
