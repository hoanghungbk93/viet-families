from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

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
