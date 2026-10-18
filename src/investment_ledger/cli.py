from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tempfile
from dataclasses import asdict
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from .classifications import import_classifications
from .comparison import ComparisonRequest, run_comparison
from .comparison_models import CostModel
from .comparison_reports import write_comparison_reports
from .db import SCHEMA_VERSION, connect, initialize, validate_schema
from .decisions import freeze_decision_packet, prepare_decision_context
from .event_study import write_event_study
from .holdings import import_holdings
from .importers import import_trades
from .models import Lot, PortfolioState, Position
from .operations import rebuild_actual_state
from .prices import import_prices
from .replay import (
    ReplayRequest,
    classifications_as_of,
    prices_as_of,
    run_replay,
)
from .reports import write_run_reports
from .risk import evaluate_portfolio, load_rules
from .scoring import load_scoring_config, score_week
from .statements import import_statement
from .universe import freeze_universe, load_comparison_config


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ledger")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init")
    init.add_argument("--db", required=True)

    trade_import = sub.add_parser("import")
    trade_import.add_argument("--db", required=True)
    trade_import.add_argument("--account", required=True)
    trade_import.add_argument("--broker", required=True, choices=("gf", "legacy"))
    trade_import.add_argument("--file", required=True)

    price_import = sub.add_parser("import-prices")
    price_import.add_argument("--db", required=True)
    price_import.add_argument("--file", required=True)

    classify = sub.add_parser("classify")
    classify.add_argument("--db", required=True)
    classify.add_argument("--file", required=True)

    replay = sub.add_parser("replay")
    replay.add_argument("--db", required=True)
    replay.add_argument("--account", required=True)
    replay.add_argument("--from", dest="date_from", required=True)
    replay.add_argument("--to", dest="date_to", required=True)
    replay.add_argument("--rules", required=True)
    replay.add_argument("--initial-state", required=True)
    replay.add_argument(
        "--sample-label",
        required=True,
        choices=("in_sample", "out_of_sample"),
    )
    replay.add_argument("--out", required=True)

    report = sub.add_parser("report")
    report.add_argument("--db", required=True)
    report.add_argument("--run-id", required=True)
    report.add_argument("--out", required=True)

    event_study = sub.add_parser("event-study")
    event_study.add_argument("--db", required=True)
    event_study.add_argument("--account", required=True)
    event_study.add_argument("--from", dest="date_from", required=True)
    event_study.add_argument("--to", dest="date_to", required=True)
    event_study.add_argument("--out", required=True)

    rebuild = sub.add_parser("rebuild")
    rebuild.add_argument("--db", required=True)
    rebuild.add_argument("--account", required=True)
    rebuild.add_argument("--from", dest="date_from", required=True)
    rebuild.add_argument("--as-of", required=True)
    rebuild.add_argument("--initial-state", required=True)
    rebuild.add_argument("--out", required=True)

    risk_check = sub.add_parser("risk-check")
    risk_check.add_argument("--db", required=True)
    risk_check.add_argument("--state", required=True)
    risk_check.add_argument("--as-of", required=True)
    risk_check.add_argument("--rules", required=True)
    risk_check.add_argument("--out", required=True)

    holdings_import = sub.add_parser("import-holdings")
    holdings_import.add_argument("--db", required=True)
    holdings_import.add_argument("--account", required=True)
    holdings_import.add_argument("--broker", required=True, choices=("gf",))
    holdings_import.add_argument("--file", required=True)
    holdings_import.add_argument("--as-of", required=True)
    holdings_import.add_argument("--summary")

    statement_import = sub.add_parser("import-statement")
    statement_import.add_argument("--db", required=True)
    statement_import.add_argument("--account", required=True)
    statement_import.add_argument("--broker", required=True, choices=("gf",))
    statement_import.add_argument("--file", required=True)

    universe = sub.add_parser("freeze-universe")
    universe.add_argument("--db", required=True)
    universe.add_argument("--account", required=True)
    universe.add_argument("--week-start", required=True)
    universe.add_argument("--cutoff", required=True)
    universe.add_argument("--holdings-as-of", required=True)
    universe.add_argument("--watchlist", required=True)
    universe.add_argument("--config", required=True)

    prepare = sub.add_parser("prepare-decisions")
    prepare.add_argument("--db", required=True)
    prepare.add_argument("--universe-id", required=True)
    prepare.add_argument("--as-of", required=True)
    prepare.add_argument("--next-session", required=True)
    prepare.add_argument("--rules", required=True)
    prepare.add_argument("--out", required=True)

    freeze = sub.add_parser("freeze-decisions")
    freeze.add_argument("--db", required=True)
    freeze.add_argument("--file", required=True)
    freeze.add_argument("--received-at", required=True)

    compare = sub.add_parser("compare")
    compare.add_argument("--db", required=True)
    compare.add_argument("--account", required=True)
    compare.add_argument("--from", dest="date_from", required=True)
    compare.add_argument("--to", dest="date_to", required=True)
    compare.add_argument("--opening-snapshot", required=True)
    compare.add_argument("--universe-id", required=True)
    compare.add_argument("--rules", required=True)
    compare.add_argument("--config", required=True)
    compare.add_argument(
        "--sample-label",
        required=True,
        choices=("backfill_unverified", "forward"),
    )
    compare.add_argument("--trading-dates", required=True)

    weekly = sub.add_parser("weekly-score")
    weekly.add_argument("--db", required=True)
    weekly.add_argument("--run-id", required=True)
    weekly.add_argument("--scoring", required=True)
    weekly.add_argument("--out", required=True)
    weekly.add_argument("--journal")

    evolve = sub.add_parser("evolve")
    evolve.add_argument("--db", required=True)
    evolve.add_argument("--through", required=True)
    evolve.add_argument("--scoring", required=True)
    evolve.add_argument("--out", required=True)

    validate = sub.add_parser("validate")
    validate.add_argument("--db", required=True)
    validate.add_argument("--json", action="store_true")
    return parser


def _load_state_document(path: Path | str) -> tuple[PortfolioState, bool]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    cash = Decimal(str(payload["cash"]))
    debt = Decimal(str(payload.get("debt", "0")))
    as_of_date = payload.get("as_of_date")
    positions: dict[str, Position] = {}
    for symbol, raw in dict(payload.get("positions", {})).items():
        item = dict(raw)
        quantity = Decimal(str(item["quantity"]))
        lots_payload = list(item.get("lots", []))
        if lots_payload:
            lots = tuple(
                Lot(str(lot["acquired_date"]), Decimal(str(lot["quantity"])))
                for lot in lots_payload
            )
        else:
            if not as_of_date:
                raise ValueError(
                    f"position {symbol} needs lots or initial as_of_date"
                )
            lots = (Lot(str(as_of_date), quantity),)
        if sum((lot.quantity for lot in lots), start=Decimal("0")) != quantity:
            raise ValueError(f"position {symbol} lot quantities do not match quantity")
        positions[str(symbol).zfill(6)] = Position(
            symbol=str(symbol).zfill(6),
            name=str(item.get("name") or symbol),
            quantity=quantity,
            average_cost=Decimal(str(item["average_cost"])),
            lots=lots,
        )
    return (
        PortfolioState(
            cash=cash,
            debt=debt,
            positions=MappingProxyType(positions),
            as_of_date=None if as_of_date is None else str(as_of_date),
        ),
        payload.get("state_verified") is True,
    )


def _load_state(path: Path | str) -> PortfolioState:
    return _load_state_document(path)[0]


def _open_initialized(path: str) -> sqlite3.Connection:
    conn = connect(path)
    try:
        problems = validate_schema(conn)
        if problems:
            raise ValueError("database is not initialized: " + "; ".join(problems))
        return conn
    except Exception:
        conn.close()
        raise


def _write_json(path: Path | str, payload: object) -> None:
    target = Path(path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=target.parent, delete=False
        ) as handle:
            temp_name = handle.name
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, target)
    finally:
        if temp_name is not None and Path(temp_name).exists():
            Path(temp_name).unlink()


def _write_text(path: Path | str, content: str) -> None:
    target = Path(path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=target.parent, delete=False
        ) as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
            temp_name = handle.name
        os.replace(temp_name, target)
    finally:
        if temp_name is not None and Path(temp_name).exists():
            Path(temp_name).unlink()


def _evolution_markdown(payload: Mapping[str, object]) -> str:
    lines = [
        "# Rule Evolution Review",
        "",
        f"- Mature samples: {payload.get('mature_samples', 0)}",
        f"- Pending samples: {payload.get('pending_samples', 0)}",
        f"- Candidates created: {payload.get('candidates_created', 0)}",
        f"- Testing records updated: {payload.get('testing_updated', 0)}",
        "",
        "## Recommendations",
        "",
    ]
    recommendations = payload.get("recommendations")
    if not isinstance(recommendations, (list, tuple)) or not recommendations:
        lines.extend(["insufficient evidence", ""])
    else:
        for item in recommendations:
            if not isinstance(item, Mapping):
                continue
            lines.extend(
                [
                    f"### {item.get('rule_key', 'unclassified rule')}",
                    "",
                    f"- Lifecycle: {item.get('lifecycle_status', 'unknown')}",
                    f"- Recommendation: {item.get('recommendation', 'insufficient evidence')}",
                    f"- Mature samples: {item.get('mature_samples', 0)}",
                    f"- Pending samples: {item.get('pending_samples', 0)}",
                    "",
                ]
            )
    lines.extend(["## Forward Evidence", ""])
    forward_count = sum(
        len(item.get("forward_evidence", ()))
        for item in recommendations or ()
        if isinstance(item, Mapping)
        and isinstance(item.get("forward_evidence"), (list, tuple))
    )
    lines.extend([f"- Evidence records: {forward_count}", ""])
    lines.extend(["## In-Sample Evidence", ""])
    in_sample_count = sum(
        len(item.get("in_sample_evidence", ()))
        for item in recommendations or ()
        if isinstance(item, Mapping)
        and isinstance(item.get("in_sample_evidence"), (list, tuple))
    )
    lines.extend(
        [
            f"- Diagnostic evidence records: {in_sample_count}",
            "- In-sample evidence cannot qualify a candidate or promotion.",
            "",
        ]
    )
    return "\n".join(lines)


def _write_evolution_artifacts(
    path: Path | str,
    payload: Mapping[str, object],
) -> tuple[Path, Path]:
    json_target = Path(path).expanduser().resolve()
    markdown_target = json_target.with_suffix(".md")
    if json_target == markdown_target:
        raise ValueError("evolution JSON output must not use a .md suffix")
    json_target.parent.mkdir(parents=True, exist_ok=True)
    contents = {
        json_target: (
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        ).encode("utf-8"),
        markdown_target: _evolution_markdown(payload).encode("utf-8"),
    }
    staged: dict[Path, Path] = {}
    backups: dict[Path, Path] = {}
    published: list[Path] = []
    try:
        for target, content in contents.items():
            descriptor, name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
            stage = Path(name)
            staged[target] = stage
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
        for target in contents:
            if target.exists() or target.is_symlink():
                descriptor, name = tempfile.mkstemp(
                    dir=target.parent, prefix=f".{target.name}.backup."
                )
                os.close(descriptor)
                backup = Path(name)
                backup.unlink()
                os.replace(target, backup)
                backups[target] = backup
        for target in contents:
            os.replace(staged[target], target)
            published.append(target)
        descriptor = os.open(json_target.parent, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except Exception:
        for target in reversed(published):
            if target.exists() or target.is_symlink():
                target.unlink()
        for target, backup in backups.items():
            if backup.exists() or backup.is_symlink():
                os.replace(backup, target)
        raise
    finally:
        for candidate in (*staged.values(), *backups.values()):
            if candidate.exists() or candidate.is_symlink():
                candidate.unlink()
    return json_target, markdown_target


def _json_safe(value: object) -> object:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _json_safe(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(child) for child in value]
    return value


def _decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None


def _print_json(payload: object) -> None:
    print(json.dumps(_json_safe(payload), ensure_ascii=False, sort_keys=True))


def _persist_rules(conn: sqlite3.Connection, rules: object) -> None:
    existing = conn.execute(
        "SELECT rules_sha256 FROM rule_versions WHERE rule_id = ?",
        (rules.rule_id,),
    ).fetchone()
    if existing is not None:
        if existing["rules_sha256"] != rules.content_sha256:
            raise ValueError("stored rule_id/content mismatch")
        return
    with conn:
        conn.execute(
            "INSERT INTO rule_versions(rule_id, rules_json, rules_sha256, created_at) "
            "VALUES(?, ?, ?, ?)",
            (
                rules.rule_id,
                json.dumps(rules.payload(), ensure_ascii=True, sort_keys=True),
                rules.content_sha256,
                datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            ),
        )


def _canonical_date(value: str, field: str) -> str:
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{field} must use canonical YYYY-MM-DD") from None
    if parsed.isoformat() != value:
        raise ValueError(f"{field} must use canonical YYYY-MM-DD")
    return parsed.isoformat()


def _parse_trading_dates(value: str, date_from: str, date_to: str) -> tuple[str, ...]:
    values = tuple(value.split(","))
    if not values or any(not item or item.strip() != item for item in values):
        raise ValueError("trading_dates must be a nonempty comma-separated list")
    canonical_values = tuple(
        _canonical_date(item, "trading_dates") for item in values
    )
    parsed = tuple(date.fromisoformat(item) for item in canonical_values)
    lower = date.fromisoformat(date_from)
    upper = date.fromisoformat(date_to)
    if tuple(sorted(parsed)) != parsed or len(set(parsed)) != len(parsed):
        raise ValueError("trading_dates must be sorted and unique")
    if any(item < lower or item > upper for item in parsed):
        raise ValueError("trading_dates must be within the requested range")
    return canonical_values


def _timestamp(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _validation_result(conn: sqlite3.Connection) -> dict[str, object]:
    problems: list[dict[str, object]] = []

    def add(code: str, details: list[object]) -> None:
        if details:
            problems.append({"code": code, "count": len(details), "details": details})

    schema = validate_schema(conn)
    add("schema", list(schema))
    foreign_keys = [
        {
            "table": row[0],
            "rowid": row[1],
            "parent": row[2],
            "foreign_key_index": row[3],
        }
        for row in conn.execute("PRAGMA foreign_key_check")
    ]
    add("foreign_key", foreign_keys)
    weekly = [
        {"week_start": row["week_start"], "count": row["n"]}
        for row in conn.execute(
            "SELECT week_start, COUNT(*) AS n FROM universe_snapshots "
            "GROUP BY week_start HAVING COUNT(*) > 1"
        )
    ]
    add("conflicting_active_weekly_snapshots", weekly)
    active_slots = [
        {"as_of_date": row["as_of_date"], "track": row["track"], "count": row["n"]}
        for row in conn.execute(
            "SELECT as_of_date, track, COUNT(*) AS n FROM decision_active_slots "
            "GROUP BY as_of_date, track HAVING COUNT(*) > 1"
        )
    ]
    ready_slots: dict[tuple[str, str], set[str]] = {}
    for row in conn.execute(
        "SELECT batch.batch_id, batch.as_of_date, batch.generation_json, orders.track "
        "FROM decision_batches AS batch LEFT JOIN decision_orders AS orders "
        "ON orders.batch_id = batch.batch_id WHERE batch.status = 'ready'"
    ):
        tracks: set[str] = set()
        if row["track"] is not None:
            tracks.add(str(row["track"]))
        try:
            generation = json.loads(row["generation_json"])
        except (json.JSONDecodeError, TypeError):
            generation = {}
        declared = generation.get("tracks") if isinstance(generation, dict) else None
        if isinstance(declared, list):
            tracks.update(str(track) for track in declared)
        for track in tracks:
            ready_slots.setdefault((str(row["as_of_date"]), track), set()).add(
                str(row["batch_id"])
            )
    duplicate_ready = [
        {"as_of_date": key[0], "track": key[1], "count": len(batch_ids)}
        for key, batch_ids in sorted(ready_slots.items())
        if len(batch_ids) > 1
    ]
    add("duplicate_active_decision_batches", active_slots + duplicate_ready)

    evidence_after_cutoff: list[dict[str, object]] = []
    snapshot_cache: dict[str, sqlite3.Row | None] = {}
    for order in conn.execute(
        "SELECT orders.decision_id, orders.evidence_snapshot_ids_json, batch.as_of_date, "
        "batch.cutoff_ts FROM decision_orders AS orders "
        "JOIN decision_batches AS batch ON batch.batch_id = orders.batch_id"
    ):
        try:
            identifiers = json.loads(order["evidence_snapshot_ids_json"])
        except (json.JSONDecodeError, TypeError):
            identifiers = []
        if not isinstance(identifiers, list):
            identifiers = []
        cutoff = _timestamp(order["cutoff_ts"])
        for identifier in identifiers:
            snapshot_id = str(identifier)
            if snapshot_id not in snapshot_cache:
                snapshot_cache[snapshot_id] = conn.execute(
                    "SELECT as_of_date, available_at FROM decision_snapshots WHERE snapshot_id = ?",
                    (snapshot_id,),
                ).fetchone()
            snapshot = snapshot_cache[snapshot_id]
            available = None if snapshot is None else _timestamp(snapshot["available_at"])
            invalid = (
                snapshot is None
                or cutoff is None
                or available is None
                or available > cutoff
                or str(snapshot["as_of_date"]) > str(order["as_of_date"])
            )
            if invalid:
                evidence_after_cutoff.append({
                    "decision_id": order["decision_id"],
                    "snapshot_id": snapshot_id,
                })
    add("decision_evidence_after_cutoff", evidence_after_cutoff)

    outside_universe = [
        {"decision_id": row["decision_id"], "symbol": row["symbol"]}
        for row in conn.execute(
            "SELECT orders.decision_id, orders.symbol FROM decision_orders AS orders "
            "JOIN decision_batches AS batch ON batch.batch_id = orders.batch_id "
            "LEFT JOIN universe_members AS member ON member.snapshot_id = batch.universe_snapshot_id "
            "AND member.symbol = orders.symbol WHERE orders.track = 'shadow' "
            "AND batch.status = 'ready' AND orders.permission = 'allowed' "
            "AND orders.verification_status = 'verified' "
            "AND (member.symbol IS NULL OR member.eligible != 1)"
        )
    ]
    add("shadow_symbol_outside_eligible_universe", outside_universe)

    shadow_balances = []
    for row in conn.execute(
        "SELECT run_id, trade_date, cash, debt FROM comparison_daily_portfolios "
        "WHERE track = 'shadow'"
    ):
        cash = _decimal(row["cash"])
        debt = _decimal(row["debt"])
        if cash is None or debt is None or cash < 0 or debt != 0:
            shadow_balances.append({
                "run_id": row["run_id"],
                "trade_date": row["trade_date"],
                "cash": row["cash"],
                "debt": row["debt"],
            })
    add("invalid_shadow_cash_or_debt", shadow_balances)

    score_bounds = []
    bounds = {
        "process_score": Decimal("50"),
        "risk_score": Decimal("30"),
        "execution_score": Decimal("20"),
        "total_score": Decimal("100"),
    }
    for row in conn.execute(
        "SELECT scorecard_id, process_score, risk_score, execution_score, total_score "
        "FROM weekly_scorecards"
    ):
        invalid_fields = []
        for field, maximum in bounds.items():
            value = _decimal(row[field])
            if row[field] is not None and (value is None or value < 0 or value > maximum):
                invalid_fields.append(field)
        if invalid_fields:
            score_bounds.append({
                "scorecard_id": row["scorecard_id"],
                "fields": invalid_fields,
            })
    add("score_outside_bounds", score_bounds)
    return {
        "status": "ok" if not problems else "error",
        "schema_version": SCHEMA_VERSION,
        "checks": {
            "schema": len(schema),
            "foreign_keys": len(foreign_keys),
            "weekly_snapshot_conflicts": len(weekly),
            "decision_batch_conflicts": len(active_slots) + len(duplicate_ready),
            "evidence_cutoff_violations": len(evidence_after_cutoff),
            "shadow_universe_violations": len(outside_universe),
            "shadow_balance_violations": len(shadow_balances),
            "score_bound_violations": len(score_bounds),
        },
        "problems": problems,
    }


def _execute(args: argparse.Namespace) -> None:
    if args.command == "init":
        conn = connect(args.db)
        try:
            initialize(conn)
        finally:
            conn.close()
        print(f"initialized db={Path(args.db).expanduser().resolve()} schema_version={SCHEMA_VERSION}")
        return

    conn = _open_initialized(args.db)
    try:
        if args.command == "import":
            result = import_trades(
                conn, args.account, args.broker, Path(args.file)
            )
            print(
                f"batch_id={result.batch_id} rows={result.imported_rows} "
                f"duplicate={str(result.duplicate).lower()}"
            )
        elif args.command == "import-prices":
            print(f"inserted_prices={import_prices(conn, Path(args.file))}")
        elif args.command == "classify":
            print(
                f"inserted_classifications={import_classifications(conn, Path(args.file))}"
            )
        elif args.command == "replay":
            initial_state, initial_state_verified = _load_state_document(
                args.initial_state
            )
            request = ReplayRequest(
                account_id=args.account,
                date_from=args.date_from,
                date_to=args.date_to,
                rules=load_rules(args.rules),
                initial_state=initial_state,
                sample_label=args.sample_label,
                initial_state_verified=initial_state_verified,
            )
            result = run_replay(conn, request)
            write_run_reports(conn, result.run_id, args.out)
            print(f"run_id={result.run_id} report_dir={Path(args.out).resolve()}")
        elif args.command == "report":
            write_run_reports(conn, args.run_id, args.out)
            print(f"run_id={args.run_id} report_dir={Path(args.out).resolve()}")
        elif args.command == "event-study":
            write_event_study(
                conn,
                account_id=args.account,
                date_from=args.date_from,
                date_to=args.date_to,
                out_dir=args.out,
            )
            print(f"event_study_dir={Path(args.out).resolve()}")
        elif args.command == "rebuild":
            initial_state, initial_state_verified = _load_state_document(
                args.initial_state
            )
            rebuilt = rebuild_actual_state(
                conn,
                account_id=args.account,
                date_from=args.date_from,
                as_of_date=args.as_of,
                initial_state=initial_state,
                initial_state_verified=initial_state_verified,
            )
            _write_json(args.out, rebuilt.to_dict())
            print(
                f"state={Path(args.out).resolve()} "
                f"actual_fidelity_complete={str(rebuilt.actual_fidelity_complete).lower()}"
            )
        elif args.command == "risk-check":
            state_payload = json.loads(Path(args.state).read_text(encoding="utf-8"))
            state_fidelity = bool(
                state_payload.get(
                    "actual_fidelity_complete",
                    state_payload.get("state_verified", False),
                )
            )
            snapshot = evaluate_portfolio(
                _load_state(args.state),
                prices_as_of(conn, args.as_of),
                classifications_as_of(conn, args.as_of),
                load_rules(args.rules),
            )
            payload = snapshot.to_dict()
            payload["as_of_date"] = args.as_of
            payload["state_fidelity_complete"] = state_fidelity
            payload["reliable_for_execution"] = bool(
                state_fidelity
                and not snapshot.missing_prices
                and not snapshot.unverified_classifications
            )
            if not state_fidelity:
                payload["reason_codes"] = list(payload["reason_codes"]) + [
                    "state_replay_incomplete"
                ]
                if payload["status"] == "green":
                    payload["status"] = "yellow"
            _write_json(args.out, payload)
            print(f"risk={Path(args.out).resolve()} status={payload['status']}")
        elif args.command == "import-holdings":
            result = import_holdings(
                conn,
                account_id=args.account,
                broker=args.broker,
                path=Path(args.file),
                as_of_date=args.as_of,
                summary_path=None if args.summary is None else Path(args.summary),
            )
            _print_json(asdict(result))
        elif args.command == "import-statement":
            result = import_statement(
                conn,
                account_id=args.account,
                broker=args.broker,
                path=Path(args.file),
            )
            _print_json(result.to_dict())
        elif args.command == "freeze-universe":
            config = load_comparison_config(args.config)
            result = freeze_universe(
                conn,
                account_id=args.account,
                week_start=args.week_start,
                cutoff_ts=args.cutoff,
                holdings_as_of=args.holdings_as_of,
                watchlist_path=Path(args.watchlist),
                max_watchlist_age_days=config.watchlist_max_age_days,
            )
            _print_json(asdict(result))
        elif args.command == "prepare-decisions":
            rules = load_rules(args.rules)
            _persist_rules(conn, rules)
            cutoff_ts = f"{args.as_of}T15:00:00+08:00"
            context = prepare_decision_context(
                conn,
                universe_snapshot_id=args.universe_id,
                as_of_date=args.as_of,
                cutoff_ts=cutoff_ts,
                next_session_date=args.next_session,
                rule_id=rules.rule_id,
            )
            _write_json(args.out, context)
            _print_json({
                "context_sha256": context["context_sha256"],
                "output": str(Path(args.out).expanduser().resolve()),
                "rule_id": rules.rule_id,
                "universe_snapshot_id": args.universe_id,
            })
        elif args.command == "freeze-decisions":
            result = freeze_decision_packet(
                conn,
                packet_path=Path(args.file),
                received_at=args.received_at,
            )
            _print_json(asdict(result))
        elif args.command == "compare":
            date_from = _canonical_date(args.date_from, "date_from")
            date_to = _canonical_date(args.date_to, "date_to")
            opening_snapshot = _canonical_date(
                args.opening_snapshot, "opening_snapshot"
            )
            config = load_comparison_config(args.config)
            rules = load_rules(args.rules)
            trading_dates = _parse_trading_dates(
                args.trading_dates, date_from, date_to
            )
            cost_model = CostModel(
                commission_rate=config.commission_rate,
                minimum_commission=config.minimum_commission,
                stamp_duty_rate=config.stamp_duty_rate,
                slippage_bps=config.slippage_bps,
                financing_daily_rate=config.financing_daily_rate,
                main_board_limit_pct=config.main_board_limit_pct,
                growth_board_limit_pct=config.growth_board_limit_pct,
                beijing_limit_pct=config.beijing_limit_pct,
                attribution_tolerance_cny=config.attribution_tolerance_cny,
            )
            result = run_comparison(
                conn,
                ComparisonRequest(
                    account_id=args.account,
                    date_from=date_from,
                    date_to=date_to,
                    opening_snapshot_date=opening_snapshot,
                    universe_snapshot_id=args.universe_id,
                    rules=rules,
                    cost_model=cost_model,
                    sample_label=args.sample_label,
                    trading_dates=trading_dates,
                ),
            )
            _print_json({
                "input_sha256": result.input_sha256,
                "reason_codes": result.reason_codes,
                "run_id": result.run_id,
                "status": result.status,
                "track_status": dict(result.track_status),
            })
        elif args.command == "weekly-score":
            scoring_config = load_scoring_config(Path(args.scoring))
            score_week(conn, args.run_id, Path(args.scoring))
            paths = write_comparison_reports(
                conn,
                args.run_id,
                args.out,
                scoring_sha256=scoring_config.scoring_sha256,
                journal_path=args.journal,
            )
            run = conn.execute(
                "SELECT status FROM comparison_runs WHERE run_id = ?",
                (args.run_id,),
            ).fetchone()
            if run is None:
                raise ValueError(f"unknown comparison run: {args.run_id}")
            _print_json({
                "files": [path.name for path in paths],
                "report_dir": os.path.abspath(os.fspath(Path(args.out).expanduser())),
                "run_id": args.run_id,
                "status": run["status"],
            })
        elif args.command == "evolve":
            scoring_config = load_scoring_config(Path(args.scoring))
            try:
                from .evolution import evaluate_rule_evolution
            except ImportError:
                raise ValueError("rule evolution is not installed") from None
            result = evaluate_rule_evolution(
                conn,
                args.through,
                scoring_sha256=scoring_config.scoring_sha256,
            )
            payload = {
                **asdict(result),
                "scoring_sha256": scoring_config.scoring_sha256,
                "scoring_version": scoring_config.version,
            }
            json_output, markdown_output = _write_evolution_artifacts(
                args.out, payload
            )
            _print_json({
                **payload,
                "output": str(json_output),
                "markdown_output": str(markdown_output),
            })
        elif args.command == "validate":
            validation = _validation_result(conn)
            if validation["problems"]:
                codes = ", ".join(
                    str(problem["code"])
                    for problem in validation["problems"]
                )
                raise ValueError(f"validation failed: {codes}")
            if args.json:
                _print_json(validation)
            else:
                print("status=ok schema_version=" + SCHEMA_VERSION)
        else:
            raise ValueError(f"unsupported command: {args.command}")
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    try:
        args = parser.parse_args(argv)
        _execute(args)
        return 0
    except SystemExit:
        raise
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
