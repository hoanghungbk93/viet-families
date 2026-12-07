from datetime import datetime

from pydantic import BaseModel, Field, field_validator


def _clean_name(v: str) -> str:
    v = v.strip()
    if not v:
        raise ValueError("Tên Nhà không được để trống")
    return v


class HouseholdIn(BaseModel):
    name: str = Field(max_length=100)
    _v = field_validator("name")(_clean_name)


class MemberOut(BaseModel):
    user_id: int
    display_name: str
    role: str


class HouseholdOut(BaseModel):
    id: int
    name: str
    my_role: str
    members: list[MemberOut]


class InviteCreateIn(BaseModel):
    max_uses: int = Field(default=5, ge=1, le=20)


class InviteCreatedOut(BaseModel):
    id: int
    code: str
    expires_at: datetime
    max_uses: int


class InviteOut(BaseModel):
    id: int
    expires_at: datetime
    max_uses: int
    used_count: int
    revoked_at: datetime | None


class JoinIn(BaseModel):
    code: str = Field(min_length=1, max_length=64)
