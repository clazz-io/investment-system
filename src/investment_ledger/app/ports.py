"""Ports: server-authoritative time, actors and request identities."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol


def new_request_id() -> str:
    return f"req_{uuid.uuid4().hex[:20]}"


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


class Clock(Protocol):
    """All "now" decisions come from the server clock, never from clients."""

    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class FixedClock:
    """Deterministic clock for tests and replays."""

    def __init__(self, instant: datetime) -> None:
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=timezone.utc)
        self._instant = instant

    def now(self) -> datetime:
        return self._instant


@dataclass(frozen=True)
class Actor:
    """Identity attached to every audited write operation."""

    name: str = "local"

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("actor name must be nonempty")
