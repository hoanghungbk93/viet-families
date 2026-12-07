import base64
import binascii
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.core.errors import AppError

Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


class AdminUserOut(BaseModel):
    id: int
    email: str
    display_name: str
    role: str
    is_active: bool
    created_at: datetime
    household_count: int


class AdminUserPage(BaseModel):
    items: list[AdminUserOut]
    next_cursor: str | None


class UserStatusIn(BaseModel):
    is_active: bool
    reason: Reason


class AuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    actor_id: int | None
    action: str
    target_type: str
    target_id: int | None
    data: dict[str, Any]
    at: datetime


class AuditPage(BaseModel):
    items: list[AuditOut]
    next_cursor: str | None


class OverviewOut(BaseModel):
    users: int
    active_users: int
    households: int
    new_users_7d: int


def encode_cursor(id_: int) -> str:
    return base64.urlsafe_b64encode(str(id_).encode()).decode().rstrip("=")


def decode_cursor(raw: str) -> int:
    try:
        text = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("ascii")
        if not (text.isascii() and text.isdigit() and 0 < int(text) <= 2**63 - 1):
            raise ValueError
        return int(text)
    except (ValueError, binascii.Error):
        raise AppError("validation_error", "cursor không hợp lệ", 422) from None
