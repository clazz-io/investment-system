from __future__ import annotations

import csv
import io
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Mapping

from .ids import sha256_bytes, sha256_file, stable_id
from .listing_identity import require_same_listing, mainland, mainland_exchange
from .db import account_reference, import_transaction


ZERO = Decimal("0")
_MISSING_NUMERIC = {"", "--"}
_BUSINESS_TYPES = {
    "银行转证券": "bank_to_broker",
    "证券转银行": "broker_to_bank",
    "融资利息": "financing_interest",
    "红利入账": "cash_dividend",
    "红利入帐": "cash_dividend",
    "股息入账": "cash_dividend",
    "送股": "stock_dividend",
    "配股": "stock_dividend",
    "拆分": "split",
    "红股入账": "account_quantity_change",
    "配股入账": "account_quantity_change",
    "新股入账": "account_quantity_change",
    "权证上账": "account_quantity_change",
}
_SYNTHETIC_DIVIDEND_SYMBOL = "000000"


@dataclass(frozen=True)
class StatementImportResult:
    batch_id: str
    external_deposits: int
    external_withdrawals: int
    financing_costs: int
    corporate_actions: int
    ignored_rows: int
    duplicate: bool
    reason_codes: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "batch_id": self.batch_id,
            "external_deposits": self.external_deposits,
            "external_withdrawals": self.external_withdrawals,
            "financing_costs": self.financing_costs,
            "corporate_actions": self.corporate_actions,
            "ignored_rows": self.ignored_rows,
            "duplicate": self.duplicate,
            "reason_codes": list(self.reason_codes),
        }


@dataclass(frozen=True)
class _StatementRow:
    source_row: int
    event_at: str
    category: str | None
    amount: Decimal | None
    symbol: str | None
    name: str
    quantity_delta: Decimal | None
    cash_per_share: Decimal | None
    share_ratio: Decimal | None
    event_key: str | None
    ignored_reason: str | None


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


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


def _first(row: Mapping[str, object], names: tuple[str, ...]) -> object:
    for name in names:
        if name in row and _text(row[name]) != "":
            return row[name]
    return ""


def _required(row: Mapping[str, object], names: tuple[str, ...], field: str, row_no: int) -> object:
    value = _first(row, names)
    if _text(value) == "":
        raise ValueError(f"row {row_no}: missing {field}")
    return value


def _date_time(row: Mapping[str, object], row_no: int) -> str:
    date_text = _text(_required(
        row,
        ("发生日期", "业务日期", "日期", "成交日期"),
        "event date",
        row_no,
    ))
    day = None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
        try:
            day = datetime.strptime(date_text, fmt).date()
            break
        except ValueError:
            pass
    if day is None:
        raise ValueError(f"row {row_no}: invalid event date")
    time_text = _text(_first(row, ("发生时间", "时间", "成交时间"))) or "00:00:00"
    for fmt in ("%H:%M:%S", "%H:%M", "%H%M%S"):
        try:
            return datetime.combine(day, datetime.strptime(time_text, fmt).time()).isoformat()
        except ValueError:
            pass
    raise ValueError(f"row {row_no}: invalid event time")


def _symbol(value: object, row_no: int, venue=None) -> str:
    return mainland(value, row_no, venue)


def _event_key(row: Mapping[str, object], row_no: int) -> str:
    serial = _text(_required(
        row,
        ("流水号", "流水序号", "业务流水号", "发生编号", "编号"),
        "stable event serial",
        row_no,
    ))
    return sha256_bytes(serial.encode("utf-8"))


def _parse_gf(path: Path, broker: str) -> list[_StatementRow]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return _parse_gf_text(handle.read(), broker)


def _parse_gf_bytes(data: bytes, broker: str) -> list[_StatementRow]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("statement CSV must be UTF-8 (BOM allowed)") from None
    return _parse_gf_text(text, broker)


def _parse_gf_text(text: str, broker: str) -> list[_StatementRow]:
    if broker != "gf":
        raise ValueError(f"unsupported broker/import format: {broker}")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if reader.fieldnames is None:
        raise ValueError("CSV has no header")
    parsed: list[_StatementRow] = []
    for row_no, row in enumerate(reader, start=2):
        event_at = _date_time(row, row_no)
        business = _text(_required(
            row,
            ("业务名称", "业务标志名称", "业务类型", "摘要"),
            "business type",
            row_no,
        ))
        category = _BUSINESS_TYPES.get(business)
        if category is None:
            parsed.append(_StatementRow(
                row_no, event_at, None, None, None, "", None, None, None,
                None, "ignored_business_type",
            ))
            continue
        amount = _decimal(
            _first(row, ("发生金额", "清算金额", "金额")), "amount", row_no,
            optional=category in {"stock_dividend", "split", "account_quantity_change"},
        )
        raw_symbol = _first(row, ("证券代码", "股票代码"))
        symbol = None if _text(raw_symbol) == "" else _symbol(raw_symbol, row_no, row.get("市场"))
        quantity_delta = _decimal(
            _first(row, ("发生数量", "成交数量", "数量")), "quantity", row_no,
            optional=True,
        )
        cash_per_share = _decimal(
            _first(row, ("每股红利", "每股派息", "每股现金红利")),
            "cash_per_share", row_no, optional=True,
        )
        share_ratio = _decimal(
            _first(row, ("送股比例", "拆分比例", "每股送股")),
            "share_ratio", row_no, optional=True,
        )
        if (
            category in {"stock_dividend", "split", "account_quantity_change"}
            and quantity_delta is None
            and share_ratio is None
        ):
            raise ValueError(f"row {row_no}: missing share change")
        parsed.append(_StatementRow(
            row_no,
            event_at,
            category,
            amount,
            symbol,
            _text(_first(row, ("证券名称", "股票名称"))),
            quantity_delta,
            cash_per_share,
            share_ratio,
            _event_key(row, row_no),
            None,
        ))
    if not parsed:
        raise ValueError("CSV contains no statement rows")
    return parsed


def _ensure_account(conn: sqlite3.Connection, account_id: str, broker: str) -> None:
    conn.execute(
        "INSERT INTO accounts(account_id, broker, account_type, base_currency, created_at, account_ref) "
        "VALUES(?, ?, 'credit', 'CNY', ?, ?) ON CONFLICT(account_id) DO NOTHING",
        (account_id, broker, _utc_now(), account_reference(account_id)),
    )


def _counts(rows: list[_StatementRow]) -> tuple[int, int, int, int, int, tuple[str, ...]]:
    categories = [row.category for row in rows]
    return (
        categories.count("bank_to_broker"),
        categories.count("broker_to_bank"),
        categories.count("financing_interest"),
        sum(
            category in {
                "cash_dividend",
                "stock_dividend",
                "split",
                "account_quantity_change",
            }
            for category in categories
        ),
        sum(row.category is None for row in rows),
        tuple(sorted({row.ignored_reason for row in rows if row.ignored_reason is not None})),
    )


def _result(batch_id: str, rows: list[_StatementRow], duplicate: bool) -> StatementImportResult:
    deposits, withdrawals, costs, actions, ignored, reasons = _counts(rows)
    return StatementImportResult(
        batch_id, deposits, withdrawals, costs, actions, ignored, duplicate, reasons
    )


def _ensure_instrument(
    conn: sqlite3.Connection,
    symbol: str,
    name: str,
) -> None:
    if symbol != _SYNTHETIC_DIVIDEND_SYMBOL:
        require_same_listing(conn, symbol)
    exchange = "UNKNOWN" if symbol == _SYNTHETIC_DIVIDEND_SYMBOL else (
        {"SSE": "SH", "SZSE": "SZ", "BSE": "BJ"}[mainland_exchange(symbol)]
    )
    instrument_name = "Unallocated dividend" if symbol == _SYNTHETIC_DIVIDEND_SYMBOL else name
    conn.execute(
        "INSERT INTO instruments(symbol, exchange, name, asset_type) VALUES(?, ?, ?, 'equity') "
        "ON CONFLICT(symbol) DO UPDATE SET name = excluded.name",
        (symbol, exchange, instrument_name),
    )


def _comparison_decimal(value: object) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _comparison_content(content: tuple[object, ...]) -> tuple[object, ...]:
    if content[0] == "cash":
        return (*content[:3], _comparison_decimal(content[3]))
    return (
        *content[:4],
        *(_comparison_decimal(value) for value in content[4:8]),
        content[8],
    )


def _matching_existing_event(
    conn: sqlite3.Connection,
    event_id: str,
    content: tuple[object, ...],
) -> bool:
    cash_row = conn.execute(
        "SELECT event_at, event_type, amount FROM cash_events WHERE event_id = ?",
        (event_id,),
    ).fetchone()
    action_row = conn.execute(
        "SELECT symbol, action_date, action_type, cash_amount, cash_per_share, "
        "quantity_delta, share_ratio, verification_status FROM corporate_actions "
        "WHERE action_id = ?",
        (event_id,),
    ).fetchone()
    if cash_row is None and action_row is None:
        return False
    if cash_row is not None and action_row is not None:
        raise ValueError("conflicting statement event")
    if cash_row is not None:
        existing = ("cash", cash_row["event_at"], cash_row["event_type"], cash_row["amount"])
    else:
        assert action_row is not None
        existing = (
            "action",
            action_row["symbol"],
            action_row["action_date"],
            action_row["action_type"],
            action_row["cash_amount"],
            action_row["cash_per_share"],
            action_row["quantity_delta"],
            action_row["share_ratio"],
            action_row["verification_status"],
        )
    if _comparison_content(existing) != _comparison_content(content):
        raise ValueError("conflicting statement event")
    return True


def import_statement(
    conn: sqlite3.Connection,
    account_id: str,
    broker: str,
    path: Path,
) -> StatementImportResult:
    source_path = Path(path).expanduser().resolve()
    if not source_path.is_file():
        raise ValueError(f"input file does not exist: {source_path}")
    return import_statement_bytes(
        conn, account_id, broker, source_path.name, source_path.read_bytes(),
        source_label=str(source_path),
    )


def import_statement_bytes(
    conn: sqlite3.Connection,
    account_id: str,
    broker: str,
    source_name: str,
    data: bytes,
    *,
    source_label: str | None = None,
    manage_transaction: bool = True,
) -> StatementImportResult:
    label = source_label if source_label is not None else f"upload://{source_name}"
    rows = _parse_gf_bytes(data, broker)
    file_hash = sha256_bytes(data)
    batch_id = stable_id("batch", account_id, file_hash)
    existing = conn.execute(
        "SELECT batch_id, status, source_kind FROM import_batches WHERE account_id = ? AND file_sha256 = ?",
        (account_id, file_hash),
    ).fetchone()
    if existing is not None and existing["status"] == "success":
        if existing["source_kind"] != "statement":
            raise ValueError("source file was imported with a different source kind")
        return _result(existing["batch_id"], rows, True)

    imported_rows = 0
    try:
        with import_transaction(conn, manage_transaction=manage_transaction):
            _ensure_account(conn, account_id, broker)
            conn.execute(
                "INSERT INTO import_batches(batch_id, account_id, broker, source_path, source_name, file_sha256, "
                "imported_at, status, raw_rows, imported_rows, source_kind) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, 'running', ?, 0, 'statement') "
                "ON CONFLICT(account_id, file_sha256) DO UPDATE SET status = 'running', "
                "raw_rows = excluded.raw_rows, imported_rows = 0, error = NULL",
                (batch_id, account_id, broker, label, source_name, file_hash, _utc_now(), len(rows)),
            )
            for row in rows:
                if row.category is None:
                    continue
                assert row.event_key is not None
                event_id = stable_id("statement_event", account_id, row.event_key)
                if row.category in {"bank_to_broker", "broker_to_bank", "financing_interest"}:
                    assert row.amount is not None
                    event_type, amount = {
                        "bank_to_broker": ("external_deposit", abs(row.amount)),
                        "broker_to_bank": ("external_withdrawal", -abs(row.amount)),
                        "financing_interest": ("financing_interest", -abs(row.amount)),
                    }[row.category]
                    content = ("cash", row.event_at, event_type, str(amount))
                    if _matching_existing_event(conn, event_id, content):
                        continue
                    conn.execute(
                        "INSERT INTO cash_events(event_id, batch_id, account_id, event_at, event_type, "
                        "amount, source_row, note) VALUES(?, ?, ?, ?, ?, ?, ?, NULL)",
                        (event_id, batch_id, account_id, row.event_at, event_type, str(amount), row.source_row),
                    )
                    imported_rows += 1
                    continue

                symbol = row.symbol or _SYNTHETIC_DIVIDEND_SYMBOL
                _ensure_instrument(conn, symbol, row.name)
                action_type = "cash_dividend" if row.category == "cash_dividend" else "share_change"
                verification_status = "verified"
                if row.category == "cash_dividend" and row.cash_per_share is None:
                    verification_status = "unverified"
                if row.category in {"stock_dividend", "split"} and row.share_ratio is None:
                    verification_status = "unverified"
                content = (
                    "action",
                    symbol,
                    row.event_at[:10],
                    action_type,
                    None if row.category != "cash_dividend" or row.amount is None else str(abs(row.amount)),
                    None if row.cash_per_share is None else str(row.cash_per_share),
                    None if row.category == "cash_dividend" or row.quantity_delta is None else str(row.quantity_delta),
                    None if row.share_ratio is None else str(row.share_ratio),
                    verification_status,
                )
                if _matching_existing_event(conn, event_id, content):
                    continue
                conn.execute(
                    "INSERT INTO corporate_actions(action_id, account_id, symbol, source_batch_id, "
                    "action_date, action_type, cash_amount, cash_per_share, quantity_delta, share_ratio, "
                    "verification_status, source_row, note) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
                    (
                        event_id,
                        account_id,
                        symbol,
                        batch_id,
                        row.event_at[:10],
                        action_type,
                        None if row.category != "cash_dividend" or row.amount is None else str(abs(row.amount)),
                        None if row.cash_per_share is None else str(row.cash_per_share),
                        None if row.category == "cash_dividend" or row.quantity_delta is None else str(row.quantity_delta),
                        None if row.share_ratio is None else str(row.share_ratio),
                        verification_status,
                        row.source_row,
                    ),
                )
                imported_rows += 1
            conn.execute(
                "UPDATE import_batches SET status = 'success', imported_rows = ?, error = NULL WHERE batch_id = ?",
                (imported_rows, batch_id),
            )
    except sqlite3.Error as exc:
        raise ValueError(f"database statement import failed: {exc}") from exc
    return _result(batch_id, rows, False)
