"""Exchange calendar service (schema v3): trading days and decision cutoffs."""
from __future__ import annotations

import csv
import io
import sqlite3
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .dto import dumps
from .errors import validation_failed

_SHANGHAI = ZoneInfo("Asia/Shanghai")
DEFAULT_EXCHANGE = "SSE"
DECISION_CUTOFF_TIME = "15:00:00"


def import_calendar_csv(
    conn: sqlite3.Connection,
    data: bytes,
    *,
    source: str,
    verification_status: str = "unverified",
) -> int:
    """Upsert calendar rows from CSV bytes
    (exchange,trade_date,is_open[,session_open_at,session_close_at])."""
    if verification_status not in {"verified", "unverified"}:
        raise validation_failed("verification_status must be verified or unverified")
    if not source.strip():
        raise validation_failed("source must be a nonempty string")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise validation_failed("calendar CSV must be UTF-8 (BOM allowed)") from None
    reader = csv.DictReader(io.StringIO(text, newline=""))
    required = {"exchange", "trade_date", "is_open"}
    if reader.fieldnames is None or not required.issubset(reader.fieldnames):
        raise validation_failed("calendar CSV missing columns: exchange,trade_date,is_open")
    parsed: list[tuple[str, str, int, str | None, str | None]] = []
    for row_no, row in enumerate(reader, start=2):
        exchange = (row.get("exchange") or "").strip()
        raw_date = (row.get("trade_date") or "").strip()
        raw_open = (row.get("is_open") or "").strip()
        if not exchange or not raw_date or raw_open not in {"0", "1"}:
            raise validation_failed(f"calendar row {row_no}: invalid exchange/date/is_open")
        try:
            trade_date = date.fromisoformat(raw_date).isoformat()
        except ValueError:
            raise validation_failed(f"calendar row {row_no}: trade_date must be YYYY-MM-DD") from None
        open_at = (row.get("session_open_at") or "").strip() or None
        close_at = (row.get("session_close_at") or "").strip() or None
        parsed.append((exchange, trade_date, int(raw_open), open_at, close_at))
    if not parsed:
        raise validation_failed("calendar CSV contains no rows")
    with conn:
        for exchange, trade_date, is_open, open_at, close_at in parsed:
            conn.execute(
                "INSERT INTO exchange_calendar(exchange, trade_date, is_open, session_open_at, "
                "session_close_at, source, verification_status) VALUES(?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(exchange, trade_date) DO UPDATE SET is_open = excluded.is_open, "
                "session_open_at = excluded.session_open_at, session_close_at = excluded.session_close_at, "
                "source = excluded.source, verification_status = excluded.verification_status",
                (exchange, trade_date, is_open, open_at, close_at, source, verification_status),
            )
    return len(parsed)


def calendar_status(conn: sqlite3.Connection, exchange: str = DEFAULT_EXCHANGE) -> dict[str, object]:
    row = conn.execute(
        "SELECT COUNT(*) AS rows, SUM(is_open) AS open_days, MAX(trade_date) AS last_date, "
        "SUM(CASE WHEN verification_status = 'unverified' THEN 1 ELSE 0 END) AS unverified "
        "FROM exchange_calendar WHERE exchange = ?",
        (exchange,),
    ).fetchone()
    if row is None or row["rows"] == 0:
        return {"populated": False, "exchange": exchange}
    return {
        "populated": True,
        "exchange": exchange,
        "rows": row["rows"],
        "open_days": row["open_days"],
        "last_date": row["last_date"],
        "unverified_rows": row["unverified"],
        "calendar_unverified": row["unverified"] > 0,
    }


def is_trading_day(conn: sqlite3.Connection, day: date, exchange: str = DEFAULT_EXCHANGE) -> bool | None:
    row = conn.execute(
        "SELECT is_open FROM exchange_calendar WHERE exchange = ? AND trade_date = ?",
        (exchange, day.isoformat()),
    ).fetchone()
    return None if row is None else bool(row["is_open"])


def next_trading_day(
    conn: sqlite3.Connection, after: date, exchange: str = DEFAULT_EXCHANGE, max_lookahead: int = 60
) -> date | None:
    row = conn.execute(
        "SELECT MIN(trade_date) AS day FROM exchange_calendar "
        "WHERE exchange = ? AND trade_date > ? AND is_open = 1",
        (exchange, after.isoformat()),
    ).fetchone()
    if row is not None and row["day"] is not None:
        return date.fromisoformat(row["day"])
    # No calendar coverage: fall back to skipping weekends without guessing
    # holidays (marked by the caller as unverified).
    candidate = after + timedelta(days=1)
    while candidate.weekday() >= 5 and (candidate - after).days <= 7:
        candidate += timedelta(days=1)
    return candidate if (candidate - after).days <= max_lookahead else None


def latest_trading_day(
    conn: sqlite3.Connection, on_or_before: date, exchange: str = DEFAULT_EXCHANGE
) -> date | None:
    row = conn.execute(
        "SELECT MAX(trade_date) AS day FROM exchange_calendar "
        "WHERE exchange = ? AND trade_date <= ? AND is_open = 1",
        (exchange, on_or_before.isoformat()),
    ).fetchone()
    if row is not None and row["day"] is not None:
        return date.fromisoformat(row["day"])
    candidate = on_or_before
    while candidate.weekday() >= 5:
        candidate -= timedelta(days=1)
    return candidate


def decision_cutoff(day: date) -> datetime:
    """Evidence cutoff for a decision date: 15:00 Asia/Shanghai."""
    hour, minute, _ = (int(part) for part in DECISION_CUTOFF_TIME.split(":"))
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=_SHANGHAI)


def now_shanghai(instant: datetime) -> datetime:
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    return instant.astimezone(_SHANGHAI)


def audit_detail(conn: sqlite3.Connection, exchange: str = DEFAULT_EXCHANGE) -> str:
    return dumps(calendar_status(conn, exchange))
