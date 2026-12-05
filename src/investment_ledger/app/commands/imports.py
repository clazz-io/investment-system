"""Import use cases: bytes in, audit trail out. No client paths reach the ledger."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import Decimal

from ... import classifications as classifications_domain
from ... import holdings as holdings_domain
from ... import importers as trades_domain
from ... import prices as prices_domain
from ... import statements as statements_domain
from .. import audit
from ..errors import AppError, from_exception
from ..ports import Actor, Clock
from ..uow import write_unit


def _run_import(conn, clock, actor, action, subject_id, call, audit_detail):
    """Commit the import outcome and its audit entry in one write unit."""
    failed_batch = None
    with write_unit(conn):
        try:
            result = call()
        except trades_domain.FailedTradeBatch as exc:
            # Partial trades were rolled back. Commit the diagnostic and its
            # audit before reporting the validation error to the adapter.
            failed_batch = exc
            action += ".failed"
            subject = exc.batch_id
            detail = {"status": "failed"}
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001 - normalized for adapters
            raise from_exception(exc) from exc
        else:
            subject = subject_id(result)
            detail = audit_detail(result)
        audit.record(
            conn,
            actor=actor,
            action=action,
            subject_type="import_batch",
            subject_id=subject,
            occurred_at=clock.now().isoformat(),
            detail=detail,
        )
    if failed_batch is not None:
        raise from_exception(failed_batch) from failed_batch
    return result


@dataclass(frozen=True)
class ImportTradesCommand:
    account_id: str
    broker: str
    source_name: str
    data: bytes


def import_trades(conn: sqlite3.Connection, clock: Clock, actor: Actor, cmd: ImportTradesCommand):
    def call():
        return trades_domain.import_trades_bytes(
            conn, cmd.account_id, cmd.broker, cmd.source_name, cmd.data, manage_transaction=False
        )

    return _run_import(
        conn, clock, actor, "import.trades", lambda result: result.batch_id, call,
        lambda result: {
            "account_ref_len": len(cmd.account_id),
            "broker": cmd.broker,
            "source_name": cmd.source_name,
            "imported_rows": result.imported_rows,
            "duplicate": result.duplicate,
        },
    )


@dataclass(frozen=True)
class ImportPricesCommand:
    source_name: str
    data: bytes


def import_prices(conn: sqlite3.Connection, clock: Clock, actor: Actor, cmd: ImportPricesCommand) -> int:
    def call():
        return prices_domain.import_prices_bytes(conn, cmd.source_name, cmd.data, known_at=clock.now().isoformat(), manage_transaction=False)

    return _run_import(
        conn, clock, actor, "import.prices", lambda result: f"prices:{cmd.source_name}", call,
        lambda result: {"source_name": cmd.source_name, "inserted": result},
    )


@dataclass(frozen=True)
class ImportClassificationsCommand:
    data: bytes


def import_classifications(
    conn: sqlite3.Connection, clock: Clock, actor: Actor, cmd: ImportClassificationsCommand
) -> int:
    def call():
        return classifications_domain.import_classifications_bytes(conn, cmd.data, known_at=clock.now().isoformat(), manage_transaction=False)

    return _run_import(
        conn, clock, actor, "import.classifications", lambda result: "classifications", call,
        lambda result: {"inserted": result},
    )


@dataclass(frozen=True)
class ImportHoldingsCommand:
    account_id: str
    broker: str
    source_name: str
    holdings_data: bytes
    as_of_date: str
    summary_data: bytes | None = None
    reconciliation_tolerance: Decimal = Decimal("1.00")


def import_holdings(conn: sqlite3.Connection, clock: Clock, actor: Actor, cmd: ImportHoldingsCommand):
    def call():
        return holdings_domain.import_holdings_bytes(
            conn,
            cmd.account_id,
            cmd.broker,
            cmd.source_name,
            cmd.holdings_data,
            cmd.as_of_date,
            summary_bytes=cmd.summary_data,
            reconciliation_tolerance=cmd.reconciliation_tolerance,
            manage_transaction=False,
        )

    return _run_import(
        conn, clock, actor, "import.holdings", lambda result: result.batch_id, call,
        lambda result: {
            "as_of_date": result.as_of_date,
            "imported_positions": result.imported_positions,
            "verification_status": result.verification_status,
            "duplicate": result.duplicate,
        },
    )


@dataclass(frozen=True)
class ImportStatementCommand:
    account_id: str
    broker: str
    source_name: str
    data: bytes


def import_statement(conn: sqlite3.Connection, clock: Clock, actor: Actor, cmd: ImportStatementCommand):
    def call():
        return statements_domain.import_statement_bytes(
            conn, cmd.account_id, cmd.broker, cmd.source_name, cmd.data, manage_transaction=False
        )

    return _run_import(
        conn, clock, actor, "import.statements", lambda result: result.batch_id, call,
        lambda result: {
            "external_deposits": result.external_deposits,
            "external_withdrawals": result.external_withdrawals,
            "financing_costs": result.financing_costs,
            "corporate_actions": result.corporate_actions,
            "duplicate": result.duplicate,
        },
    )
