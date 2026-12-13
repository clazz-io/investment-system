from __future__ import annotations

import csv
import io
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .listing_identity import require_same_listing, mainland, mainland_exchange
from .db import import_transaction
from .ids import stable_id


FIELDS = (
    "symbol",
    "valid_from",
    "valid_to",
    "stock_type",
    "framework_bucket",
    "industry",
    "industry_chain",
    "profit_driver",
    "trade_risk",
    "verification_status",
    "source",
)


def _symbol(value: object, row_no: int, venue=None) -> str:
    return mainland(value, row_no, venue)


_exchange = mainland_exchange


def import_classifications(conn: sqlite3.Connection, path: Path | str) -> int:
    source_path = Path(path).expanduser().resolve()
    return import_classifications_bytes(conn, source_path.read_bytes())


def import_classifications_bytes(
    conn: sqlite3.Connection, data: bytes, *, known_at: str | None = None, manage_transaction: bool = True
) -> int:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("classification CSV must be UTF-8 (BOM allowed)") from None
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if reader.fieldnames is None or not set(FIELDS).issubset(reader.fieldnames):
        missing = sorted(set(FIELDS) - set(reader.fieldnames or []))
        raise ValueError(f"classification CSV missing columns: {', '.join(missing)}")
    parsed: list[dict[str, str | None]] = []
    for row_no, row in enumerate(reader, start=2):
        normalized = {
            field: (str(row.get(field) or "").strip() or None) for field in FIELDS
        }
        normalized["symbol"] = _symbol(row.get("symbol"), row_no, row.get("exchange") or row.get("market"))
        if normalized["valid_from"] is None:
            raise ValueError(f"row {row_no}: valid_from is required")
        if normalized["verification_status"] not in {"verified", "unverified"}:
            raise ValueError(
                f"row {row_no}: verification_status must be verified or unverified"
            )
        if normalized["source"] is None:
            raise ValueError(f"row {row_no}: source is required")
        parsed.append(normalized)

    registered = known_at or datetime.now(timezone.utc).isoformat()
    inserted = 0
    with import_transaction(conn, manage_transaction=manage_transaction):
        for row in parsed:
            symbol = str(row["symbol"])
            require_same_listing(conn, symbol)
            conn.execute(
                "INSERT INTO instruments(symbol, exchange, name, asset_type) "
                "VALUES(?, ?, ?, 'equity') ON CONFLICT(symbol) DO NOTHING",
                (symbol, _exchange(symbol), symbol),
            )
            classification_id = stable_id(
                "class",
                *(row[field] for field in FIELDS),
            )
            cursor = conn.execute(
                "INSERT INTO instrument_classifications(classification_id, symbol, valid_from, "
                "valid_to, stock_type, framework_bucket, industry, industry_chain, profit_driver, "
                "trade_risk, verification_status, source, known_at) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(classification_id) DO NOTHING",
                (
                    classification_id,
                    symbol,
                    row["valid_from"],
                    row["valid_to"],
                    row["stock_type"],
                    row["framework_bucket"],
                    row["industry"],
                    row["industry_chain"],
                    row["profit_driver"],
                    row["trade_risk"],
                    row["verification_status"],
                    row["source"],
                    registered,
                ),
            )
            inserted += max(cursor.rowcount, 0)
    return inserted

