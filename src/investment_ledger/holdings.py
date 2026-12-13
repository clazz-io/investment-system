from __future__ import annotations

import csv
import io
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from .ids import sha256_bytes, stable_id
from .listing_identity import require_same_listing, mainland
from .db import account_reference, import_transaction
from .models import Lot, PortfolioState, Position


ZERO = Decimal("0")
_MISSING_NUMERIC = {"", "--"}
_MARKETS = {"上海": "SH", "深圳": "SZ"}


@dataclass(frozen=True)
class HoldingsImportResult:
    batch_id: str
    as_of_date: str
    imported_positions: int
    verification_status: str
    duplicate: bool
    reason_codes: tuple[str, ...]


@dataclass(frozen=True)
class SnapshotLoadResult:
    state: PortfolioState | None
    positions: Mapping[str, Position]
    as_of_date: str
    verified: bool
    reason_codes: tuple[str, ...]


@dataclass(frozen=True)
class _Holding:
    source_row: int
    symbol: str
    exchange: str
    name: str
    available_quantity: Decimal | None
    quantity: Decimal
    average_cost: Decimal | None
    market_price: Decimal | None
    market_value: Decimal
    financed_quantity: Decimal | None
    financed_debt: Decimal | None


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _decimal(value: object, field: str, row_no: int, *, optional: bool = False) -> Decimal | None:
    raw = _text(value).replace("\t", "").replace(" ", "").replace(",", "").replace("%", "")
    if raw in _MISSING_NUMERIC:
        if optional:
            return None
        raise ValueError(f"row {row_no}: missing {field}")
    try:
        number = Decimal(raw)
    except (InvalidOperation, ValueError):
        raise ValueError(f"row {row_no}: invalid {field}") from None
    if not number.is_finite():
        raise ValueError(f"row {row_no}: non-finite {field}")
    return number


def _symbol(value: object, row_no: int, venue=None) -> str:
    return mainland(value, row_no, venue)


def _market(value: object, row_no: int) -> str:
    try:
        return _MARKETS[_text(value)]
    except KeyError:
        raise ValueError(f"row {row_no}: unsupported market") from None


def _field(row: Mapping[str, object], name: str, row_no: int) -> object:
    if name not in row:
        raise ValueError(f"row {row_no}: missing {name}")
    return row[name]


def _parse_gf(path: Path, broker: str) -> list[_Holding]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return _parse_gf_text(handle.read(), broker)


def _parse_gf_text(text: str, broker: str) -> list[_Holding]:
    if broker != "gf":
        raise ValueError(f"unsupported broker/import format: {broker}")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if reader.fieldnames is None:
        raise ValueError("CSV has no header")
    holdings: list[_Holding] = []
    for row_no, row in enumerate(reader, start=2):
        quantity = _decimal(_field(row, "当前数量", row_no), "quantity", row_no)
        market_value = _decimal(_field(row, "市值", row_no), "market_value", row_no)
        assert quantity is not None
        assert market_value is not None
        holdings.append(_Holding(
            source_row=row_no,
            symbol=_symbol(_field(row, "证券代码", row_no), row_no, _field(row, "市场", row_no)),
            exchange=_market(_field(row, "市场", row_no), row_no),
            name=_text(_field(row, "证券名称", row_no)),
            available_quantity=_decimal(
                _field(row, "可用数量", row_no), "available_quantity", row_no, optional=True
            ),
            quantity=quantity,
            average_cost=_decimal(
                _field(row, "成本价", row_no), "average_cost", row_no, optional=True
            ),
            market_price=_decimal(
                _field(row, "市值价", row_no), "market_price", row_no, optional=True
            ),
            market_value=market_value,
            financed_quantity=_decimal(
                _field(row, "融资负债数量", row_no), "financed_quantity", row_no, optional=True
            ),
            financed_debt=_decimal(
                _field(row, "融资负债金额", row_no), "financed_debt", row_no, optional=True
            ),
        ))
    if not holdings:
        raise ValueError("CSV contains no holdings rows")
    return holdings


def _parse_summary(data: bytes | None) -> Mapping[str, object] | None:
    if data is None:
        return None
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError("invalid account summary") from None
    if not isinstance(payload, dict):
        raise ValueError("invalid account summary")
    return payload


def _summary_decimal(summary: Mapping[str, object], field: str) -> Decimal:
    value = _decimal(summary.get(field), field, 0)
    assert value is not None
    return value


def _verification(
    holdings: list[_Holding],
    summary: Mapping[str, object] | None,
    tolerance: Decimal,
) -> tuple[str, tuple[str, ...], dict[str, Decimal | None]]:
    computed_market_value = sum((item.market_value for item in holdings), ZERO)
    fields: dict[str, Decimal | None] = {
        "net_asset": None,
        "cash": None,
        "debt": None,
        "stock_market_value": computed_market_value,
        "maintenance_ratio": None,
    }
    if summary is None:
        return "unverified", ("missing_account_summary",), fields

    fields.update({
        "net_asset": _summary_decimal(summary, "net_asset"),
        "cash": _summary_decimal(summary, "cash"),
        "debt": _summary_decimal(summary, "debt"),
        "stock_market_value": _summary_decimal(summary, "stock_market_value"),
        "maintenance_ratio": _summary_decimal(summary, "maintenance_ratio"),
    })
    identity_nav = fields["cash"] + computed_market_value - fields["debt"]
    assert fields["stock_market_value"] is not None
    assert fields["net_asset"] is not None
    reasons: list[str] = []
    if summary.get("state_verified") is not True:
        reasons.append("summary_state_unverified")
    if abs(computed_market_value - fields["stock_market_value"]) > tolerance:
        reasons.append("stock_market_value_reconciliation_failed")
    if abs(identity_nav - fields["net_asset"]) > tolerance:
        reasons.append("nav_reconciliation_failed")
    if not reasons:
        return "verified", (), fields
    return "unverified", tuple(reasons), fields


def _ensure_account(conn: sqlite3.Connection, account_id: str, broker: str) -> None:
    conn.execute(
        "INSERT INTO accounts(account_id, broker, account_type, base_currency, created_at, account_ref) "
        "VALUES(?, ?, 'credit', 'CNY', ?, ?) ON CONFLICT(account_id) DO NOTHING",
        (account_id, broker, _utc_now(), account_reference(account_id)),
    )


def _combined_input_hash(holdings_bytes: bytes, summary_bytes: bytes | None) -> str:
    summary = b"" if summary_bytes is None else summary_bytes
    has_summary = b"1" if summary_bytes is not None else b"0"
    payload = b"holdings\x00" + has_summary
    payload += len(holdings_bytes).to_bytes(8, "big") + holdings_bytes
    payload += len(summary).to_bytes(8, "big") + summary
    return sha256_bytes(payload)


def import_holdings(
    conn: sqlite3.Connection,
    account_id: str,
    broker: str,
    path: Path,
    as_of_date: str,
    summary_path: Path | None = None,
    reconciliation_tolerance: Decimal = Decimal("1.00"),
) -> HoldingsImportResult:
    source_path = Path(path).expanduser().resolve()
    if not source_path.is_file():
        raise ValueError(f"input file does not exist: {source_path}")
    try:
        holdings_bytes = source_path.read_bytes()
        summary_bytes = (
            None
            if summary_path is None
            else Path(summary_path).expanduser().resolve().read_bytes()
        )
    except OSError:
        raise ValueError("unable to read holdings import input") from None
    return import_holdings_bytes(
        conn,
        account_id,
        broker,
        source_path.name,
        holdings_bytes,
        as_of_date,
        summary_bytes=summary_bytes,
        reconciliation_tolerance=reconciliation_tolerance,
        source_label=str(source_path),
    )


def import_holdings_bytes(
    conn: sqlite3.Connection,
    account_id: str,
    broker: str,
    source_name: str,
    holdings_data: bytes,
    as_of_date: str,
    *,
    summary_bytes: bytes | None = None,
    reconciliation_tolerance: Decimal = Decimal("1.00"),
    source_label: str | None = None,
    manage_transaction: bool = True,
) -> HoldingsImportResult:
    label = source_label if source_label is not None else f"upload://{source_name}"
    file_hash = _combined_input_hash(holdings_data, summary_bytes)
    batch_id = stable_id("batch", account_id, file_hash)
    existing = conn.execute(
        "SELECT batch_id, status FROM import_batches WHERE account_id = ? AND file_sha256 = ?",
        (account_id, file_hash),
    ).fetchone()
    if existing is not None and existing["status"] == "success":
        snapshot = conn.execute(
            "SELECT source_batch_id FROM account_snapshots WHERE account_id = ? AND as_of_date = ?",
            (account_id, as_of_date),
        ).fetchone()
        if snapshot is None or snapshot["source_batch_id"] != existing["batch_id"]:
            raise ValueError("conflicting holdings snapshot")
        position_count = conn.execute(
            "SELECT COUNT(*) FROM account_snapshot_positions WHERE source_batch_id = ?",
            (existing["batch_id"],),
        ).fetchone()[0]
        loaded = load_snapshot_state(conn, account_id, as_of_date)
        return HoldingsImportResult(
            existing["batch_id"],
            as_of_date,
            position_count,
            "verified" if loaded.verified else "unverified",
            True,
            loaded.reason_codes,
        )

    conflict = conn.execute(
        "SELECT source_batch_id FROM account_snapshots WHERE account_id = ? AND as_of_date = ?",
        (account_id, as_of_date),
    ).fetchone()
    if conflict is not None:
        raise ValueError("conflicting holdings snapshot")

    try:
        holdings_text = holdings_data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("holdings CSV must be UTF-8 (BOM allowed)") from None
    holdings = _parse_gf_text(holdings_text, broker)
    summary = _parse_summary(summary_bytes)
    verification_status, reasons, fields = _verification(
        holdings, summary, reconciliation_tolerance
    )
    try:
        with import_transaction(conn, manage_transaction=manage_transaction):
            _ensure_account(conn, account_id, broker)
            conn.execute(
                "INSERT INTO import_batches(batch_id, account_id, broker, source_path, source_name, file_sha256, "
                "imported_at, status, raw_rows, imported_rows, source_kind) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, 'running', ?, 0, 'holdings')",
                (batch_id, account_id, broker, label, source_name, file_hash, _utc_now(), len(holdings)),
            )
            conn.execute(
                "INSERT INTO account_snapshots(account_id, as_of_date, net_asset, cash, debt, "
                "stock_market_value, maintenance_ratio, source_batch_id, verification_status, "
                "verification_reasons_json, reconciliation_tolerance) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    account_id,
                    as_of_date,
                    None if fields["net_asset"] is None else str(fields["net_asset"]),
                    None if fields["cash"] is None else str(fields["cash"]),
                    None if fields["debt"] is None else str(fields["debt"]),
                    str(fields["stock_market_value"]),
                    None if fields["maintenance_ratio"] is None else str(fields["maintenance_ratio"]),
                    batch_id,
                    verification_status,
                    json.dumps(reasons, ensure_ascii=True, separators=(",", ":")),
                    str(reconciliation_tolerance),
                ),
            )
            if summary is not None and ("currency" in summary or "valuation_at" in summary):
                from .app.audit import record
                from .app.ports import Actor
                metadata={k:summary.get(k) for k in ("currency","valuation_at")}
                if any(v is not None and not isinstance(v,str) for v in metadata.values()):
                    raise ValueError("invalid valuation metadata")
                record(conn,actor=Actor("holdings-import"),action="holdings_valuation",subject_type="import_batch",
                       subject_id=batch_id, occurred_at=_utc_now(), detail=metadata)
            for holding in holdings:
                require_same_listing(conn, holding.symbol)
                conn.execute(
                    "INSERT INTO instruments(symbol, exchange, name, asset_type) VALUES(?, ?, ?, 'equity') "
                    "ON CONFLICT(symbol) DO UPDATE SET exchange = excluded.exchange, name = excluded.name",
                    (holding.symbol, holding.exchange, holding.name),
                )
                conn.execute(
                    "INSERT INTO account_snapshot_positions(account_id, as_of_date, symbol, source_batch_id, "
                    "name, quantity, available_quantity, average_cost, market_price, market_value, "
                    "financed_quantity, financed_debt, verification_status) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        account_id,
                        as_of_date,
                        holding.symbol,
                        batch_id,
                        holding.name,
                        str(holding.quantity),
                        None if holding.available_quantity is None else str(holding.available_quantity),
                        None if holding.average_cost is None else str(holding.average_cost),
                        None if holding.market_price is None else str(holding.market_price),
                        str(holding.market_value),
                        None if holding.financed_quantity is None else str(holding.financed_quantity),
                        None if holding.financed_debt is None else str(holding.financed_debt),
                        verification_status,
                    ),
                )
            conn.execute(
                "UPDATE import_batches SET status = 'success', imported_rows = ?, error = NULL WHERE batch_id = ?",
                (len(holdings), batch_id),
            )
    except sqlite3.Error as exc:
        raise ValueError(f"database holdings import failed: {exc}") from exc
    return HoldingsImportResult(
        batch_id, as_of_date, len(holdings), verification_status, False, reasons
    )


def load_snapshot_state(
    conn: sqlite3.Connection,
    account_id: str,
    as_of_date: str,
) -> SnapshotLoadResult:
    snapshot = conn.execute(
        "SELECT * FROM account_snapshots WHERE account_id = ? AND as_of_date = ?",
        (account_id, as_of_date),
    ).fetchone()
    if snapshot is None:
        raise ValueError("missing holdings snapshot")
    rows = conn.execute(
        "SELECT * FROM account_snapshot_positions WHERE account_id = ? AND as_of_date = ? "
        "ORDER BY symbol",
        (account_id, as_of_date),
    ).fetchall()
    positions = {
        row["symbol"]: Position(
            symbol=row["symbol"],
            name=row["name"],
            quantity=Decimal(row["quantity"]),
            average_cost=ZERO if row["average_cost"] is None else Decimal(row["average_cost"]),
            lots=(Lot(as_of_date, Decimal(row["quantity"])),),
        )
        for row in rows
        if Decimal(row["quantity"]) != ZERO  # closed lines remain in the source statement
    }
    try:
        reasons = tuple(json.loads(snapshot["verification_reasons_json"]))
    except (TypeError, json.JSONDecodeError):
        raise ValueError("invalid stored snapshot verification metadata") from None
    verified = snapshot["verification_status"] == "verified"
    account_totals_available = all(
        snapshot[field] is not None
        for field in ("net_asset", "cash", "debt", "stock_market_value")
    )
    state = None
    if verified and account_totals_available:
        state = PortfolioState(
            cash=Decimal(snapshot["cash"]),
            debt=Decimal(snapshot["debt"]),
            positions=MappingProxyType(positions),
            as_of_date=as_of_date,
        )
    return SnapshotLoadResult(
        state=state,
        positions=MappingProxyType(positions),
        as_of_date=as_of_date,
        verified=verified,
        reason_codes=reasons,
    )
