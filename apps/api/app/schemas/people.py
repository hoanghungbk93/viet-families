from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.errors import AppError
from app.core.timeutil import vn_today
from app.services.lunar import month_length, solar_to_lunar

Gender = Literal["male", "female", "other"]
DEATH_FIELDS = ("death_lunar_day", "death_lunar_month", "death_lunar_year", "death_is_leap_month", "death_solar_date")
YEAR_MIN, YEAR_MAX = 1900, 2100


def _clean_name(v: str | None) -> str:
    if v is None or not v.strip():
        raise ValueError("Tên không được để trống")
    return v.strip()


class PersonIn(BaseModel):
    full_name: str = Field(max_length=120)
    gender: Gender | None = None
    birth_date: date | None = None
    is_deceased: bool = False
    death_lunar_day: int | None = Field(default=None, ge=1, le=30)
    death_lunar_month: int | None = Field(default=None, ge=1, le=12)
    death_lunar_year: int | None = Field(default=None, ge=YEAR_MIN, le=YEAR_MAX)
    death_is_leap_month: bool = False
    death_solar_date: date | None = None
    notes: str | None = Field(default=None, max_length=2000)
    _name = field_validator("full_name")(_clean_name)


class PersonPatch(BaseModel):
    """Chỉ các trường có trong body mới đổi (model_dump(exclude_unset=True))."""

    full_name: str | None = Field(default=None, max_length=120)
    gender: Gender | None = None
    birth_date: date | None = None
    is_deceased: bool | None = None
    death_lunar_day: int | None = Field(default=None, ge=1, le=30)
    death_lunar_month: int | None = Field(default=None, ge=1, le=12)
    death_lunar_year: int | None = Field(default=None, ge=YEAR_MIN, le=YEAR_MAX)
    death_is_leap_month: bool | None = None
    death_solar_date: date | None = None
    notes: str | None = Field(default=None, max_length=2000)
    _name = field_validator("full_name")(_clean_name)

    @field_validator("is_deceased", "death_is_leap_month")
    @classmethod
    def _not_null(cls, v):
        if v is None:
            raise ValueError("Không được để null")
        return v


class PersonOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: str
    gender: str | None
    birth_date: date | None
    is_deceased: bool
    death_lunar_day: int | None
    death_lunar_month: int | None
    death_lunar_year: int | None
    death_is_leap_month: bool
    death_solar_date: date | None
    notes: str | None
    linked_user_id: int | None
    version: int


class PeoplePage(BaseModel):
    items: list[PersonOut]
    next_cursor: int | None


class RelationshipIn(BaseModel):
    kind: Literal["parent_child", "spouse"]
    a_person_id: int = Field(ge=1, le=2**63 - 1)
    b_person_id: int = Field(ge=1, le=2**63 - 1)


class RelationshipOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    a_person_id: int
    b_person_id: int


class FamilyTreeOut(BaseModel):
    people: list[PersonOut]
    relationships: list[RelationshipOut]


class AnniversaryOut(BaseModel):
    person_id: int
    full_name: str
    lunar_day: int
    lunar_month: int
    date: date


def _invalid(msg: str) -> AppError:
    return AppError("invalid_death_date", msg, 422)


def validate_death(f: dict) -> dict:
    """Kiểm và chuẩn hoá thông tin ngày mất trên bản ghi đã gộp. Trả về dict các trường death_* sau chuẩn hoá."""
    out = {k: f.get(k) for k in DEATH_FIELDS}
    out["death_is_leap_month"] = bool(out["death_is_leap_month"])
    day, month, year, leap, solar = (out[k] for k in DEATH_FIELDS[:3] + ("death_is_leap_month", "death_solar_date"))
    if not f.get("is_deceased"):
        if any(v not in (None, False) for v in out.values()):
            raise _invalid("Có ngày mất thì phải đánh dấu là đã mất")
        return out
    derived = None
    if solar is not None:
        if not YEAR_MIN <= solar.year <= YEAR_MAX:
            raise _invalid("Ngày mất dương nằm ngoài khoảng hỗ trợ")
        if solar > vn_today():
            raise _invalid("Ngày mất dương không được sau hôm nay")
        try:
            derived = solar_to_lunar(solar)
        except (ValueError, IndexError, StopIteration):
            raise _invalid("Không đổi được ngày mất dương sang âm") from None
        if day is None and month is None:
            day, month, year, leap = derived.day, derived.month, derived.year, derived.is_leap
        elif year is None:
            year = derived.year  # có ngày dương thì năm âm suy ra được, không để mất
    if (day is None) != (month is None):
        raise _invalid("Ngày mất âm cần có cả ngày và tháng")
    if day is not None and year is not None:
        try:
            length = month_length(month, year, leap)
        except ValueError:
            raise _invalid(f"Năm {year} không có tháng {month}{' nhuận' if leap else ''}") from None
        if day > length:
            raise _invalid(f"Tháng {month} năm {year} chỉ có {length} ngày")
    if derived is not None and (
        (day, month, leap) != (derived.day, derived.month, derived.is_leap)
        or (year is not None and year != derived.year)
    ):
        raise AppError("death_date_mismatch", "Ngày mất âm và dương không khớp nhau", 422)
    out.update(death_lunar_day=day, death_lunar_month=month, death_lunar_year=year, death_is_leap_month=leap)
    return out
