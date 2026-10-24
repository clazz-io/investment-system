"""Stable application error codes shared by the CLI and web adapters."""
from __future__ import annotations

import sqlite3
from typing import Mapping


class AppError(Exception):
    """Application-level error with a stable code and HTTP status mapping."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: Mapping[str, object] | None = None,
        http_status: int = 400,
        fields: tuple[Mapping[str, str], ...] = (),
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = dict(details or {})
        self.http_status = http_status
        self.fields = tuple(fields)


def validation_failed(message: str) -> AppError:
    return AppError("validation_failed", message, http_status=422)


def macro_validation_failed(
    message: str, *, details: Mapping[str, object] | None = None
) -> AppError:
    return AppError(
        "macro_validation_failed",
        message,
        details=details,
        http_status=422,
    )


def not_found(message: str) -> AppError:
    return AppError("not_found", message, http_status=404)


def database_busy(message: str) -> AppError:
    return AppError("database_busy", message, http_status=503)


def from_exception(exc: Exception) -> AppError:
    """Map a domain exception to a stable AppError without losing detail."""
    if isinstance(exc, AppError):
        return exc
    if isinstance(exc, TimeoutError):
        return database_busy(f"write lock timeout: {exc}")
    if isinstance(exc, sqlite3.OperationalError):
        text = str(exc).lower()
        if "locked" in text or "busy" in text:
            return database_busy(f"database busy: {exc}")
        return AppError("internal_error", str(exc), http_status=500)
    if isinstance(exc, (ValueError, LookupError, KeyError)):
        return validation_failed(str(exc))
    return AppError("internal_error", str(exc), http_status=500)
