import re
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

ExpoToken = Annotated[str, StringConstraints(max_length=200, pattern=r"^Expo(nent)?PushToken\[[^\[\]\s]+\]$")]


class DeviceIn(BaseModel):
    platform: Literal["ios", "android"]
    expo_token: ExpoToken


class ReminderPrefIn(BaseModel):
    kind: Literal["class", "anniversary", "live_activity"]
    person_id: int | None = Field(None, ge=1, le=2**63 - 1)
    enabled: bool


class ReminderPrefOut(ReminderPrefIn):
    model_config = ConfigDict(from_attributes=True)


_HEX_TOKEN = r"^[0-9a-fA-F]{32,200}$"
_CLASS_KEY = re.compile(r"^class:([1-9][0-9]{0,17}):(\d{4}-\d{2}-\d{2})$")


def parse_activity_key(key: str) -> tuple[int, date] | None:
    """'class:{schedule_id}:{YYYY-MM-DD}' -> (schedule_id, ngày), hoặc None nếu sai dạng."""
    m = _CLASS_KEY.match(key)
    if not m:
        return None
    try:
        return int(m.group(1)), date.fromisoformat(m.group(2))
    except ValueError:
        return None


class LiveActivityTokenIn(BaseModel):
    kind: Literal["start", "update"]
    token: Annotated[str, StringConstraints(pattern=_HEX_TOKEN)]
    activity_key: Annotated[str, StringConstraints(max_length=100)] | None = None

    @model_validator(mode="after")
    def _check_key(self):
        if self.kind == "start" and self.activity_key is not None:
            raise ValueError("token start không có activity_key")
        if self.kind == "update" and (self.activity_key is None or parse_activity_key(self.activity_key) is None):
            raise ValueError("activity_key phải có dạng class:{schedule_id}:{YYYY-MM-DD}")
        return self
