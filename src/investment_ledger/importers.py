from __future__ import annotations

import csv
import io
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Mapping

from .ids import sha256_bytes, sha256_file, stable_id
from .db import account_reference, import_transaction


class ImportValidationError(ValueError):
    pass


class FailedTradeBatch(ImportValidationError):
    """A rejected trade import with a diagnostic row in the transaction."""

    def __init__(self, batch_id: str, message: str):
        super().__init__(message)
        self.batch_id = batch_id


@dataclass(frozen=True)
class ImportResult:
    batch_id: str
    raw_rows: int
    imported_rows: int
    duplicate: bool


@dataclass(frozen=True)
class NormalizedTrade:
    source_row: int
    traded_at: str
    trade_date: str
    symbol: str
    exchange: str
    name: str
    business_type: str
    raw_business_type: str
    quantity: Decimal
    price: Decimal
    settlement_amount: Decimal
    fee: Decimal | None
    financing: bool
    trade_class: str | None
    framework_permission: str | None
    debt_before: Decimal | None
    debt_after: Decimal | None


BUSINESS_TYPES = {
    "普通买入": ("cash_buy", 1, False),
    "证券买入": ("cash_buy", 1, False),
    "买入": ("cash_buy", 1, False),
    "普通卖出": ("cash_sell", -1, False),
    "证券卖出": ("cash_sell", -1, False),
    "卖出": ("cash_sell", -1, False),
    "融资买入": ("financing_buy", 1, True),
    "还款卖出": ("repayment_sell", -1, True),
}

GF_ALIASES = {
    "date": ("成交日期", "委托日期", "发生日期"),
    "time": ("成交时间", "委托时间", "发生时间"),
    "symbol": ("证券代码", "股票代码"),
    "name": ("证券名称", "股票名称"),
    "business": ("业务名称", "业务类型", "摘要"),
    "quantity": ("成交数量", "发生数量"),
    "price": ("成交价格", "成交均价"),
    "settlement": ("清算金额", "发生金额", "成交金额"),
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _decimal(value: object, field: str, row_no: int) -> Decimal:
    raw = _text(value).replace(",", "")
    try:
        number = Decimal(raw)
    except (InvalidOperation, ValueError):
        raise ImportValidationError(
            f"row {row_no}: invalid {field}: {value!r}"
        ) from None
    if not number.is_finite():
        raise ImportValidationError(f"row {row_no}: non-finite {field}")
    return number


def _optional_decimal(value: object, field: str, row_no: int) -> Decimal | None:
    if _text(value) == "":
        return None
    return _decimal(value, field, row_no)


def _parse_date(value: object, row_no: int) -> str:
    raw = _text(value)
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
        try:
            return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            pass
    raise ImportValidationError(f"row {row_no}: invalid trade date: {raw!r}")


def _parse_datetime(date_value: object, time_value: object, row_no: int) -> str:
    day = _parse_date(date_value, row_no)
    raw_time = _text(time_value) or "00:00:00"
    for fmt in ("%H:%M:%S", "%H:%M", "%H%M%S"):
        try:
            parsed_time = datetime.strptime(raw_time, fmt).time()
            return datetime.combine(date.fromisoformat(day), parsed_time).isoformat()
        except ValueError:
            pass
    raise ImportValidationError(f"row {row_no}: invalid trade time: {raw_time!r}")


def _normalize_symbol(value: object, row_no: int) -> str:
    raw = _text(value).split(".")[0]
    if not raw.isdigit():
        raise ImportValidationError(f"row {row_no}: invalid symbol: {value!r}")
    return raw.zfill(6)


def _exchange(symbol: str) -> str:
    if symbol.startswith(("5", "6", "9")):
        return "SSE"
    if symbol.startswith(("0", "1", "2", "3")):
        return "SZSE"
    if symbol.startswith(("4", "8")):
        return "BSE"
    return "UNKNOWN"


def _business(value: object, row_no: int) -> tuple[str, int, bool, str]:
    raw = _text(value)
    if raw not in BUSINESS_TYPES:
        raise ImportValidationError(f"row {row_no}: unsupported business type: {raw!r}")
    normalized, direction, financing = BUSINESS_TYPES[raw]
    return normalized, direction, financing, raw


def _fee(
    quantity: Decimal,
    price: Decimal,
    settlement: Decimal,
    direction: int,
) -> Decimal | None:
    gross = abs(quantity) * price
    estimated = abs(settlement) - gross if direction > 0 else gross - abs(settlement)
    if estimated < 0:
        return None
    return estimated.quantize(Decimal("0.01"))


def _find(row: Mapping[str, object], logical: str, row_no: int) -> object:
    for alias in GF_ALIASES[logical]:
        if alias in row and _text(row[alias]) != "":
            return row[alias]
    raise ImportValidationError(
        f"row {row_no}: missing {logical}; accepted columns: {', '.join(GF_ALIASES[logical])}"
    )


def _normalize_gf(row: Mapping[str, object], row_no: int) -> NormalizedTrade:
    business_type, direction, financing, raw_business = _business(
        _find(row, "business", row_no), row_no
    )
    raw_quantity = _decimal(_find(row, "quantity", row_no), "quantity", row_no)
    quantity = abs(raw_quantity) * direction
    price = _decimal(_find(row, "price", row_no), "price", row_no)
    settlement = _decimal(
        _find(row, "settlement", row_no), "settlement_amount", row_no
    )
    trade_date = _parse_date(_find(row, "date", row_no), row_no)
    traded_at = _parse_datetime(
        trade_date, _find(row, "time", row_no), row_no
    )
    symbol = _normalize_symbol(_find(row, "symbol", row_no), row_no)
    name = _text(_find(row, "name", row_no))
    return NormalizedTrade(
        source_row=row_no,
        traded_at=traded_at,
        trade_date=trade_date,
        symbol=symbol,
        exchange=_exchange(symbol),
        name=name,
        business_type=business_type,
        raw_business_type=raw_business,
        quantity=quantity,
        price=price,
        settlement_amount=settlement,
        fee=_fee(quantity, price, settlement, direction),
        financing=financing,
        trade_class=None,
        framework_permission=None,
        debt_before=None,
        debt_after=None,
    )


def _normalize_legacy(row: Mapping[str, object], row_no: int) -> NormalizedTrade:
    required = (
        "date",
        "symbol",
        "name",
        "biz",
        "成交数量_num",
        "成交价格_num",
        "清算金额_num",
    )
    missing = [field for field in required if _text(row.get(field)) == ""]
    if missing:
        raise ImportValidationError(
            f"row {row_no}: missing legacy fields: {', '.join(missing)}"
        )
    business_type, direction, financing, raw_business = _business(row["biz"], row_no)
    raw_quantity = _decimal(row["成交数量_num"], "quantity", row_no)
    quantity = abs(raw_quantity) * direction
    price = _decimal(row["成交价格_num"], "price", row_no)
    settlement = _decimal(row["清算金额_num"], "settlement_amount", row_no)
    trade_date = _parse_date(row["date"], row_no)
    dt_value = _text(row.get("dt"))
    if dt_value:
        try:
            traded_at = datetime.fromisoformat(dt_value).replace(microsecond=0).isoformat()
        except ValueError:
            raise ImportValidationError(
                f"row {row_no}: invalid legacy dt: {dt_value!r}"
            ) from None
    else:
        traded_at = f"{trade_date}T00:00:00"
    symbol = _normalize_symbol(row["symbol"], row_no)
    return NormalizedTrade(
        source_row=row_no,
        traded_at=traded_at,
        trade_date=trade_date,
        symbol=symbol,
        exchange=_exchange(symbol),
        name=_text(row["name"]),
        business_type=business_type,
        raw_business_type=raw_business,
        quantity=quantity,
        price=price,
        settlement_amount=settlement,
        fee=_fee(quantity, price, settlement, direction),
        financing=financing,
        trade_class=_text(row.get("trade_class")) or None,
        framework_permission=_text(row.get("framework_permission")) or None,
        debt_before=_optional_decimal(row.get("approx_debt_before"), "debt_before", row_no),
        debt_after=_optional_decimal(row.get("approx_debt_after"), "debt_after", row_no),
    )


def _parse_file(path: Path, broker: str) -> list[NormalizedTrade]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return _parse_text(handle.read(), broker)


def _parse_text(text: str, broker: str) -> list[NormalizedTrade]:
    if broker not in {"legacy", "gf"}:
        raise ImportValidationError(f"unsupported broker/import format: {broker}")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if reader.fieldnames is None:
        raise ImportValidationError("CSV has no header")
    normalizer = _normalize_legacy if broker == "legacy" else _normalize_gf
    return [normalizer(row, row_no) for row_no, row in enumerate(reader, start=2)]


def _ensure_account(
    conn: sqlite3.Connection,
    account_id: str,
    broker: str,
) -> None:
    conn.execute(
        "INSERT INTO accounts(account_id, broker, account_type, base_currency, created_at, account_ref) "
        "VALUES(?, ?, 'credit', 'CNY', ?, ?) ON CONFLICT(account_id) DO NOTHING",
        (account_id, broker, _utc_now(), account_reference(account_id)),
    )


def _record_failed_batch(
    conn: sqlite3.Connection,
    batch_id: str,
    account_id: str,
    broker: str,
    source_label: str,
    file_hash: str,
    error: str,
) -> None:
    _ensure_account(conn, account_id, broker)
    conn.execute(
        "INSERT INTO import_batches(batch_id, account_id, broker, source_path, "
        "file_sha256, imported_at, status, raw_rows, imported_rows, error) "
        "VALUES(?, ?, ?, ?, ?, ?, 'failed', 0, 0, ?) "
        "ON CONFLICT(account_id, file_sha256) DO UPDATE SET "
        "status = 'failed', error = excluded.error",
        (batch_id, account_id, broker, source_label, file_hash, _utc_now(), error),
    )


def import_trades(
    conn: sqlite3.Connection,
    account_id: str,
    broker: str,
    path: Path | str,
) -> ImportResult:
    source_path = Path(path).expanduser().resolve()
    if not source_path.is_file():
        raise ImportValidationError(f"input file does not exist: {source_path}")
    try:
        data = source_path.read_bytes()
    except OSError:
        raise ImportValidationError(f"unable to read input file: {source_path}") from None
    return import_trades_bytes(
        conn, account_id, broker, source_path.name, data, source_label=str(source_path)
    )


def import_trades_bytes(
    conn: sqlite3.Connection,
    account_id: str,
    broker: str,
    source_name: str,
    data: bytes,
    *,
    source_label: str | None = None,
    manage_transaction: bool = True,
) -> ImportResult:
    """Import trades from raw bytes. ``source_label`` defaults to an opaque
    ``upload://`` reference so client filesystem paths never reach the ledger."""
    file_hash = sha256_bytes(data)
    batch_id = stable_id("batch", account_id, file_hash)
    label = source_label if source_label is not None else f"upload://{source_name}"

    existing = conn.execute(
        "SELECT batch_id, raw_rows, imported_rows, status, error "
        "FROM import_batches WHERE account_id = ? AND file_sha256 = ?",
        (account_id, file_hash),
    ).fetchone()
    if existing is not None and existing["status"] == "success":
        return ImportResult(
            batch_id=existing["batch_id"],
            raw_rows=existing["raw_rows"],
            imported_rows=existing["imported_rows"],
            duplicate=True,
        )

    try:
        trades = _parse_bytes(data, broker)
        if not trades:
            raise ImportValidationError("CSV contains no trade rows")
        with import_transaction(conn, manage_transaction=manage_transaction):
            _ensure_account(conn, account_id, broker)
            conn.execute(
                "INSERT INTO import_batches(batch_id, account_id, broker, source_path, "
                "source_name, file_sha256, imported_at, status, raw_rows, imported_rows) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, 'running', ?, 0) "
                "ON CONFLICT(account_id, file_sha256) DO UPDATE SET "
                "status = 'running', raw_rows = excluded.raw_rows, imported_rows = 0, error = NULL",
                (
                    batch_id,
                    account_id,
                    broker,
                    label,
                    source_name,
                    file_hash,
                    _utc_now(),
                    len(trades),
                ),
            )
            for trade in trades:
                conn.execute(
                    "INSERT INTO instruments(symbol, exchange, name, asset_type) "
                    "VALUES(?, ?, ?, 'equity') "
                    "ON CONFLICT(symbol) DO UPDATE SET name = excluded.name",
                    (trade.symbol, trade.exchange, trade.name),
                )
                trade_id = stable_id(
                    "trade",
                    account_id,
                    file_hash,
                    trade.source_row,
                    trade.traded_at,
                    trade.symbol,
                    trade.business_type,
                    trade.quantity,
                    trade.price,
                    trade.settlement_amount,
                )
                conn.execute(
                    "INSERT INTO trades(trade_id, batch_id, account_id, source_row, "
                    "traded_at, trade_date, symbol, name, business_type, raw_business_type, "
                    "quantity, price, settlement_amount, fee, financing, trade_class, "
                    "framework_permission, debt_before, debt_after) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        trade_id,
                        batch_id,
                        account_id,
                        trade.source_row,
                        trade.traded_at,
                        trade.trade_date,
                        trade.symbol,
                        trade.name,
                        trade.business_type,
                        trade.raw_business_type,
                        str(trade.quantity),
                        str(trade.price),
                        str(trade.settlement_amount),
                        None if trade.fee is None else f"{trade.fee:.2f}",
                        int(trade.financing),
                        trade.trade_class,
                        trade.framework_permission,
                        None if trade.debt_before is None else str(trade.debt_before),
                        None if trade.debt_after is None else str(trade.debt_after),
                    ),
                )
            conn.execute(
                "UPDATE import_batches SET status = 'success', imported_rows = ?, error = NULL "
                "WHERE batch_id = ?",
                (len(trades), batch_id),
            )
    except (sqlite3.Error, ImportValidationError) as exc:
        with import_transaction(conn, manage_transaction=manage_transaction):
            _record_failed_batch(conn, batch_id, account_id, broker, label, file_hash, str(exc))
        message = f"database import failed: {exc}" if isinstance(exc, sqlite3.Error) else str(exc)
        raise FailedTradeBatch(batch_id, message) from exc

    return ImportResult(batch_id, len(trades), len(trades), False)


def _parse_bytes(data: bytes, broker: str) -> list[NormalizedTrade]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ImportValidationError("CSV must be UTF-8 (BOM allowed)") from None
    return _parse_text(text, broker)
