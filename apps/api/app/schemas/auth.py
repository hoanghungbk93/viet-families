import re
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field, StringConstraints

from app.core.security import normalize_email
from app.models.auth import User

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _check_email(v: str) -> str:
    if len(v) > 254 or not _EMAIL_RE.match(v):
        raise ValueError("Email không hợp lệ")
    return v


def _normalize(v: object) -> object:
    return normalize_email(v) if isinstance(v, str) else v


Email = Annotated[str, BeforeValidator(_normalize), AfterValidator(_check_email)]
Password = Annotated[str, Field(min_length=1, max_length=128)]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
OtpCode = Annotated[str, StringConstraints(pattern=r"^\d{6}$")]


class RegisterIn(BaseModel):
    email: Email
    password: Password
    display_name: DisplayName


class LoginIn(BaseModel):
    email: Email
    password: Password


class RefreshIn(BaseModel):
    refresh_token: Annotated[str, Field(min_length=1, max_length=256)]


class EmailIn(BaseModel):
    email: Email


class VerifyEmailIn(BaseModel):
    email: Email
    code: OtpCode


class PasswordResetIn(BaseModel):
    email: Email
    code: OtpCode
    new_password: Password


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"


class UserOut(BaseModel):
    id: int
    email: str
    display_name: str
    role: str
    email_verified: bool

    @classmethod
    def from_user(cls, user: User) -> Self:
        return cls(
            id=user.id,
            email=user.email,
            display_name=user.display_name,
            role=user.role,
            email_verified=user.email_verified_at is not None,
        )
