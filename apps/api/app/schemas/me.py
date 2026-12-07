from typing import Self

from pydantic import BaseModel

from app.models.auth import User
from app.schemas.auth import DisplayName, Password, UserOut


class MeOut(UserOut):
    household_id: int | None = None

    @classmethod
    def from_user(cls, user: User, household_id: int | None = None) -> Self:
        return cls(**UserOut.from_user(user).model_dump(), household_id=household_id)


class MeUpdateIn(BaseModel):
    display_name: DisplayName


class PasswordChangeIn(BaseModel):
    old_password: Password
    new_password: Password


class DeleteAccountIn(BaseModel):
    password: Password
