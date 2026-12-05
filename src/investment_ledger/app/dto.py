"""Canonical JSON encoding for DTOs and API responses.

Rules (docs/web-design.md §7.1): amounts are decimal strings (never floats),
dates are YYYY-MM-DD, timestamps are RFC 3339 with offset, None stays null,
enums are stable lowercase tokens."""
from __future__ import annotations

import json
from dataclasses import dataclass, is_dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping


def to_json(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        return to_json(value.__dict__)
    if isinstance(value, Mapping):
        return {str(key): to_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [to_json(item) for item in value]
    if isinstance(value, Path):
        raise TypeError("paths must never enter API payloads")
    raise TypeError(f"unsupported type for JSON encoding: {type(value).__name__}")


def dumps(value: Any) -> str:
    return json.dumps(to_json(value), ensure_ascii=False, sort_keys=True)


@dataclass(frozen=True)
class Page:
    """Cursor-paginated list payload."""

    items: tuple
    next_cursor: str | None

    def to_dict(self) -> dict[str, object]:
        return {"items": list(self.items), "next_cursor": self.next_cursor}
