"""Gửi push qua Expo Push Service (Expo chuyển tiếp tới APNs/FCM)."""

import logging
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from app.core.config import settings

log = logging.getLogger("app.push")

EXPO_SEND = "https://exp.host/--/api/v2/push/send"
BATCH = 100  # Expo nhận tối đa 100 tin mỗi request
DEVICE_NOT_REGISTERED = "DeviceNotRegistered"


@dataclass
class PushMessage:
    to: str
    title: str
    body: str
    data: dict = field(default_factory=dict)


@dataclass
class PushResult:
    ok: bool
    ticket_id: str | None = None
    error: str | None = None  # ví dụ DeviceNotRegistered


class PushProvider(Protocol):
    async def send(self, messages: list[PushMessage]) -> list[PushResult]:
        """Trả đúng một kết quả cho mỗi tin, cùng thứ tự."""
        ...


class ExpoPushProvider:
    def __init__(self, access_token: str | None = None) -> None:
        token = settings.expo_access_token if access_token is None else access_token
        self._headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if token:
            self._headers["Authorization"] = f"Bearer {token}"

    async def send(self, messages: list[PushMessage]) -> list[PushResult]:
        out: list[PushResult] = []
        async with httpx.AsyncClient(timeout=15, headers=self._headers) as client:
            for i in range(0, len(messages), BATCH):
                chunk = messages[i : i + BATCH]
                payload = [{"to": m.to, "title": m.title, "body": m.body, "data": m.data, "sound": "default"} for m in chunk]
                try:
                    resp = await client.post(EXPO_SEND, json=payload)
                    resp.raise_for_status()
                    tickets = resp.json()["data"]
                    if len(tickets) != len(chunk):
                        raise ValueError(f"{len(tickets)} ticket cho {len(chunk)} tin")
                except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                    log.warning("expo push hỏng (%d tin): %r", len(chunk), exc)
                    out.extend(PushResult(ok=False, error="TransportError") for _ in chunk)
                    continue
                for t in tickets:
                    if t.get("status") == "ok":
                        out.append(PushResult(ok=True, ticket_id=t.get("id")))
                    else:
                        out.append(PushResult(ok=False, error=(t.get("details") or {}).get("error") or "Error"))
        return out


class FakePushProvider:
    """Cho test: ghi tin đã gửi vào `.sent`; token trong `dead_tokens` bị báo DeviceNotRegistered."""

    def __init__(self) -> None:
        self.sent: list[PushMessage] = []
        self.dead_tokens: set[str] = set()

    async def send(self, messages: list[PushMessage]) -> list[PushResult]:
        out = []
        for m in messages:
            if m.to in self.dead_tokens:
                out.append(PushResult(ok=False, error=DEVICE_NOT_REGISTERED))
            else:
                self.sent.append(m)
                out.append(PushResult(ok=True, ticket_id=f"fake-{len(self.sent)}"))
        return out
