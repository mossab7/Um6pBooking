from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta


@dataclass(frozen=True)
class LinkToken:
    raw: str
    digest: str
    expires_at: datetime


def create_link_token(ttl_seconds: int = 600) -> LinkToken:
    raw = secrets.token_urlsafe(32)
    return LinkToken(
        raw=raw,
        digest=hashlib.sha256(raw.encode()).hexdigest(),
        expires_at=datetime.now(UTC) + timedelta(seconds=ttl_seconds),
    )


def hash_chat_id(chat_id: str) -> str:
    return hashlib.sha256(chat_id.encode()).hexdigest()


class TelegramTransport:
    def send_message(self, chat_id: str, text: str) -> None:
        raise NotImplementedError


class FakeTelegramTransport(TelegramTransport):
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    def send_message(self, chat_id: str, text: str) -> None:
        self.messages.append((chat_id, text))
