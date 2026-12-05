from __future__ import annotations

import csv
import io
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .db import import_transaction


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass(frozen=True)
class ForwardMetrics:
    status: str
    bars_available: int
    return_pct: Decimal | None
    max_drawdown: Decimal | None
    max_runup: Decimal | None


def _decimal(value: object, field: str, row_no: int) -> Decimal:
    raw = "" if value is None else str(value).strip().replace(",", "")
    try:
        number = Decimal(raw)
    except (InvalidOperation, ValueError):
        raise ValueError(f"row {row_no}: invalid {field}: {value!r}") from None
    if not number.is_finite():
        raise ValueError(f"row {row_no}: non-finite {field}")
    return number


def _date(value: object, row_no: int) -> str:
    raw = "" if value is None else str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
        try:
            return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            pass
    raise ValueError(f"row {row_no}: invalid date: {raw!r}")


def _symbol(value: object, row_no: int) -> str:
    raw = "" if value is None else str(value).strip()
    if raw.startswith(("sh", "sz", "bj")):
        raw = raw[2:]
    raw = raw.split(".")[0]
    if not raw.isdigit():
        raise ValueError(f"row {row_no}: invalid symbol: {value!r}")
    return raw.zfill(6)


def _exchange(symbol: str) -> str:
    if symbol.startswith(("5", "6", "9")):
        return "SSE"
    if symbol.startswith(("0", "1", "2", "3")):
        return "SZSE"
    if symbol.startswith(("4", "8")):
        return "BSE"
    return "UNKNOWN"


def import_prices(conn: sqlite3.Connection, path: Path | str) -> int:
    source_path = Path(path).expanduser().resolve()
    return import_prices_bytes(conn, source_path.name, source_path.read_bytes())


def import_prices_bytes(
    conn: sqlite3.Connection, source_name: str, data: bytes, *,
    known_at: str | None = None, manage_transaction: bool = True,
) -> int:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("price CSV must be UTF-8 (BOM allowed)") from None
    inserted = 0
    reader = csv.DictReader(io.StringIO(text, newline=""))
    required = {"symbol", "date", "high", "low", "close"}
    if reader.fieldnames is None or not required.issubset(reader.fieldnames):
        missing = sorted(required - set(reader.fieldnames or []))
        raise ValueError(f"price CSV missing columns: {', '.join(missing)}")
    ingested_at = known_at or _utc_now()
    with import_transaction(conn, manage_transaction=manage_transaction):
        for row_no, row in enumerate(reader, start=2):
            symbol = _symbol(row.get("symbol"), row_no)
            trade_date = _date(row.get("date"), row_no)
            source = str(row.get("source") or source_name).strip()
            adjustment = str(row.get("adjustment") or "").strip()
            if not adjustment:
                adjustment = "qfq" if "qfq" in source.lower() else "unknown"
            conn.execute(
                "INSERT INTO instruments(symbol, exchange, name, asset_type) "
                "VALUES(?, ?, ?, 'equity') ON CONFLICT(symbol) DO NOTHING",
                (symbol, _exchange(symbol), str(row.get("name") or symbol).strip()),
            )
            cursor = conn.execute(
                "INSERT INTO market_prices(symbol, trade_date, open, high, low, close, "
                "volume, adjustment, source, ingested_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(symbol, trade_date, adjustment) DO NOTHING",
                (
                    symbol,
                    trade_date,
                    None
                    if str(row.get("open") or "").strip() == ""
                    else str(_decimal(row.get("open"), "open", row_no)),
                    str(_decimal(row.get("high"), "high", row_no)),
                    str(_decimal(row.get("low"), "low", row_no)),
                    str(_decimal(row.get("close"), "close", row_no)),
                    None
                    if str(row.get("volume") or "").strip() == ""
                    else str(_decimal(row.get("volume"), "volume", row_no)),
                    adjustment,
                    source,
                    ingested_at,
                ),
            )
            inserted += max(cursor.rowcount, 0)
    return inserted


def _preferred_adjustment(conn: sqlite3.Connection, symbol: str) -> str | None:
    row = conn.execute(
        "SELECT adjustment, COUNT(*) AS n FROM market_prices WHERE symbol = ? "
        "GROUP BY adjustment ORDER BY CASE WHEN adjustment = 'qfq' THEN 0 ELSE 1 END, n DESC "
        "LIMIT 1",
        (symbol,),
    ).fetchone()
    return None if row is None else str(row["adjustment"])


def forward_metrics(
    conn: sqlite3.Connection,
    symbol: str,
    entry_date: str,
    entry_price: Decimal,
    horizon: int,
) -> ForwardMetrics:
    if horizon <= 0:
        raise ValueError("horizon must be positive")
    if entry_price <= 0:
        raise ValueError("entry_price must be positive")
    normalized_symbol = symbol.zfill(6)
    adjustment = _preferred_adjustment(conn, normalized_symbol)
    if adjustment is None:
        return ForwardMetrics("missing", 0, None, None, None)
    rows = conn.execute(
        "SELECT trade_date, high, low, close FROM market_prices "
        "WHERE symbol = ? AND adjustment = ? AND trade_date >= ? "
        "ORDER BY trade_date LIMIT ?",
        (normalized_symbol, adjustment, entry_date, horizon + 1),
    ).fetchall()
    if not rows or rows[0]["trade_date"] != entry_date:
        return ForwardMetrics("missing", 0, None, None, None)
    bars_available = len(rows) - 1
    if bars_available < horizon:
        return ForwardMetrics("pending", bars_available, None, None, None)
    close = Decimal(rows[-1]["close"])
    lows = [Decimal(row["low"]) for row in rows]
    highs = [Decimal(row["high"]) for row in rows]
    return ForwardMetrics(
        status="mature",
        bars_available=bars_available,
        return_pct=close / entry_price - Decimal("1"),
        max_drawdown=min(lows) / entry_price - Decimal("1"),
        max_runup=max(highs) / entry_price - Decimal("1"),
    )

