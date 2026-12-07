import base64
import binascii
import hashlib
import json
import re
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

from app.core.errors import AppError
from app.core.timeutil import DATE_YEAR_MAX, DATE_YEAR_MIN, BoundedDate
from app.models.expenses import MAX_AMOUNT_VND

Amount = StrictInt  # StrictInt: không nhận chuỗi, số thập phân hay bool
_MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _name(v: str | None) -> str:
    if v is None or not v.strip():
        raise ValueError("Không được để trống")
    return v.strip()


class CategoryIn(BaseModel):
    name: str = Field(max_length=50)
    icon: str = Field(max_length=32)
    sort: int = Field(default=0, ge=0, le=10_000)
    _n = field_validator("name", "icon")(_name)


class CategoryPatch(BaseModel):
    name: str | None = Field(default=None, max_length=50)
    icon: str | None = Field(default=None, max_length=32)
    sort: int | None = Field(default=None, ge=0, le=10_000)

    @model_validator(mode="after")
    def _no_nulls(self):
        for f in self.model_fields_set:
            if getattr(self, f) is None:
                raise ValueError(f"{f} không được null")
        for f in ("name", "icon"):
            if f in self.model_fields_set:
                setattr(self, f, _name(getattr(self, f)))
        return self


class CategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    icon: str
    sort: int


class ExpenseIn(BaseModel):
    amount_vnd: Amount = Field(gt=0, le=MAX_AMOUNT_VND)
    category_id: int = Field(ge=1, le=2**63 - 1)
    spent_on: BoundedDate
    paid_by_user_id: int | None = Field(default=None, ge=1, le=2**63 - 1)
    note: str | None = Field(default=None, max_length=500)

    @field_validator("note")
    @classmethod
    def _note(cls, v: str | None) -> str | None:
        return (v.strip() or None) if v is not None else None


class ExpensePatch(BaseModel):
    amount_vnd: Amount | None = Field(default=None, gt=0, le=MAX_AMOUNT_VND)
    category_id: int | None = Field(default=None, ge=1, le=2**63 - 1)
    spent_on: BoundedDate | None = None
    paid_by_user_id: int | None = Field(default=None, ge=1, le=2**63 - 1)
    note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _no_nulls(self):
        for f in self.model_fields_set & {"amount_vnd", "category_id", "spent_on", "paid_by_user_id"}:
            if getattr(self, f) is None:
                raise ValueError(f"{f} không được null")
        if self.note is not None:
            self.note = self.note.strip() or None
        return self


class ExpenseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    amount_vnd: int
    category_id: int
    spent_on: date
    paid_by_user_id: int | None
    note: str | None
    created_by: int | None
    version: int
    created_at: datetime
    updated_at: datetime


class ExpensePage(BaseModel):
    items: list[ExpenseOut]
    next_cursor: str | None


class CategoryTotal(BaseModel):
    category_id: int
    name: str
    total: int


class PayerTotal(BaseModel):
    user_id: int | None
    display_name: str
    total: int


class SummaryOut(BaseModel):
    total: int
    by_category: list[CategoryTotal]
    by_payer: list[PayerTotal]


def request_hash(body: BaseModel) -> str:
    """sha256 của JSON chuẩn (khoá sắp xếp, không khoảng trắng) của body đã kiểm tra."""
    canon = json.dumps(body.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canon.encode()).hexdigest()


def check_idempotency_key(raw: str | None) -> str:
    if raw is None:
        raise AppError("idempotency_key_required", "Thiếu header Idempotency-Key", 400)
    if not _KEY_RE.fullmatch(raw):
        raise AppError("idempotency_key_invalid", "Idempotency-Key gồm 1-64 ký tự chữ, số, _ hoặc -", 400)
    return raw


def month_range(month: str) -> tuple[date, date]:
    """'YYYY-MM' -> [đầu tháng, đầu tháng sau). Sai định dạng -> 422."""
    m = _MONTH_RE.fullmatch(month)
    if not m or not DATE_YEAR_MIN <= int(m[1]) <= DATE_YEAR_MAX:
        raise AppError("validation_error", "month phải có dạng YYYY-MM", 422)
    y, mo = int(m[1]), int(m[2])
    return date(y, mo, 1), date(y + (mo == 12), mo % 12 + 1, 1)


def encode_cursor(spent_on: date, id_: int) -> str:
    return base64.urlsafe_b64encode(f"{spent_on.isoformat()},{id_}".encode()).decode().rstrip("=")


def decode_cursor(raw: str) -> tuple[date, int]:
    try:
        text = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("ascii")
        d, i = text.split(",")
        if not (i.isascii() and i.isdigit() and 0 < int(i) <= 2**63 - 1):
            raise ValueError
        return date.fromisoformat(d), int(i)
    except (ValueError, binascii.Error):
        raise AppError("validation_error", "cursor không hợp lệ", 422) from None
