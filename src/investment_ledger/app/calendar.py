"""Exchange calendar service (schema v3): trading days and decision cutoffs."""
from __future__ import annotations

import csv
import io
import sqlite3
from datetime import date, datetime, time, timedelta, timezone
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
    (exchange,trade_date,is_open[,session_open_at,session_close_at,closure_kind])."""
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
    parsed = []
    seen = {}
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
        closure = (row.get("closure_kind") or "").strip() or None
        if closure and (raw_open == "1" or closure not in ("holiday", "special", "weekend")):
            raise validation_failed(f"calendar row {row_no}: invalid closure_kind")
        key = exchange, trade_date
        fields = int(raw_open), open_at, close_at, closure
        if seen.setdefault(key, fields) != fields:
            raise validation_failed(f"calendar row {row_no}: conflicting session")
        parsed.append((*key, *fields))
    if not parsed:
        raise validation_failed("calendar CSV contains no rows")
    with conn:
        from ..market_sessions import record_session
        from ..research_store import Book

        versioned = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='research_store'").fetchone()
        book = None
        for exchange, trade_date, is_open, open_at, close_at, closure in parsed:
            if versioned:
                book = book or Book(conn, datetime.now(timezone.utc))
                record_session(book, exchange, trade_date, source, dict(
                    is_open=is_open, session_open_at=open_at, session_close_at=close_at,
                    verification_status=verification_status, closure_kind=closure,
                ))
            conn.execute(
                "INSERT INTO exchange_calendar(exchange, trade_date, is_open, session_open_at, "
                "session_close_at, source, verification_status) VALUES(?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(exchange, trade_date) DO UPDATE SET is_open = excluded.is_open, "
                "session_open_at = excluded.session_open_at, session_close_at = excluded.session_close_at, "
                "source = excluded.source, verification_status = excluded.verification_status",
                (exchange, trade_date, is_open, open_at, close_at, source, verification_status),
            )
    return len(parsed)


def calendar_status(conn: sqlite3.Connection, exchange: str = DEFAULT_EXCHANGE, *, as_of: date | None = None) -> dict[str, object]:
    row = conn.execute(
        "SELECT COUNT(*) AS rows, SUM(is_open) AS open_days, MAX(trade_date) AS last_date, "
        "SUM(CASE WHEN verification_status = 'unverified' THEN 1 ELSE 0 END) AS unverified "
        "FROM exchange_calendar WHERE exchange = ?" + (" AND trade_date <= ?" if as_of else ""),
        (exchange, as_of.isoformat()) if as_of else (exchange,),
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


def utc_instant(value: str | None) -> str | None:
    """A comparable instant preserving microseconds; undated legacy records are unknown."""
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo is not None:
            return stamp.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except (OverflowError, ValueError):
        pass
    return None


def register_utc_clock(conn: sqlite3.Connection) -> None:
    # Re-registering a SQLite function with a live cursor on this connection fails.
    if conn.execute("SELECT 1 FROM pragma_function_list WHERE name='utc_instant' AND narg=1").fetchone() is None:
        conn.create_function("utc_instant", 1, utc_instant, deterministic=True)


def latest_completed_daily_bar_date(conn: sqlite3.Connection, instant: datetime) -> date:
    """Date-only bars and closing snapshots become usable at the local market close."""
    local = instant.astimezone(_SHANGHAI)
    day = local.date()
    row = conn.execute(
        "SELECT is_open, session_close_at FROM exchange_calendar "
        "WHERE exchange=? AND trade_date=? AND verification_status='verified'",
        (DEFAULT_EXCHANGE, day.isoformat()),
    ).fetchone()
    close = decision_cutoff(day)
    if row is not None and row["session_close_at"]:
        stamp = row["session_close_at"]
        try:
            close = datetime.combine(day, time.fromisoformat(stamp))
        except ValueError:
            close = datetime.fromisoformat(stamp)
        if close.tzinfo is None:
            close = close.replace(tzinfo=_SHANGHAI)
        if close.astimezone(_SHANGHAI).date() != day:
            raise ValueError("calendar session_close_at is outside the session date")
    if (row is not None and not row["is_open"]) or local < close:
        return day - timedelta(days=1)
    return day


def execution_cutoff(session: date) -> datetime:
    """Existing next-session decision deadline, in exchange local time."""
    return datetime.combine(session, time(9, 15), tzinfo=_SHANGHAI)


def verified_session_days(conn: sqlite3.Connection, after: date, session: date) -> list[sqlite3.Row]:
    """Return the source rows establishing the next trading day, or [] for an evidence gap."""
    if session <= after:
        raise ValueError("next_session_date must follow as_of_date")
    rows = conn.execute(
        "SELECT trade_date, is_open, verification_status, source FROM exchange_calendar "
        "WHERE exchange = ? AND trade_date > ? AND trade_date <= ? ORDER BY trade_date",
        (DEFAULT_EXCHANGE, after.isoformat(), session.isoformat()),
    ).fetchall()
    for row in rows:
        if row["verification_status"] == "verified":
            expected_open = row["trade_date"] == session.isoformat()
            if bool(row["is_open"]) != expected_open:
                raise ValueError("next_session_date conflicts with the verified exchange calendar")
    if len(rows) != (session - after).days or any(row["verification_status"] != "verified" for row in rows):
        return []
    return rows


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
