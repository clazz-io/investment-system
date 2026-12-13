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
from .decisions import prepare_decision_context
from .event_study import write_event_study
from .holdings import import_holdings
from .industry_profiles import (
    load_industry_profiles,
    required_industry_evidence,
    resolve_industry_profile,
)
from .importers import import_trades
from .listing_identity import mainland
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
from .app.queries.validation import validation_result
from .app.errors import AppError, from_exception
from .app.queries import macro as macro_queries
from .backtest import (
    audit_ledger_database,
    audit_input_files,
    run_backtest,
    synthetic_request,
    write_backtest_reports,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ledger")
    sub = parser.add_subparsers(dest="command", required=True)

    snapshot = sub.add_parser("export-wealth", help="Export a signed household snapshot from verified holdings")
    for name in ("db","account","alias","as-of","signing-key","out"):
        snapshot.add_argument("--"+name,required=True)
    snapshot.add_argument("--revision",type=int,default=1)

    init = sub.add_parser("init")
    init.add_argument("--db", required=True)
    init.add_argument("--originals", type=Path)

    trade_import = sub.add_parser("import")
    trade_import.add_argument("--db", required=True)
    trade_import.add_argument("--account", required=True)
    trade_import.add_argument("--broker", required=True, choices=("gf", "legacy"))
    trade_import.add_argument("--file", required=True)

    calendar = sub.add_parser("import-calendar", help="import documented exchange sessions from a local CSV")
    calendar.add_argument("--db", required=True)
    calendar.add_argument("--file", required=True)
    calendar.add_argument("--source", required=True)
    calendar.add_argument("--verification-status", choices=("verified", "unverified"), default="unverified")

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
    freeze.add_argument("--received-at", help="optional client-declared time for audit; the local clock supplies the receipt")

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

    web = sub.add_parser("web")
    web.add_argument("--db", required=True)
    web.add_argument("--host", default="127.0.0.1")
    web.add_argument("--port", type=int, default=8787)
    web.add_argument("--read-only", action="store_true")
    web.add_argument("--research-write", action="store_true",
                     help="enable the authenticated local research workbench with separate credentials")
    web.add_argument("--research-db", type=Path)
    web.add_argument("--disable-cockpit", action="store_true", help="disable R1 Web research projections")
    web.add_argument("--remote-account", action="append", default=[])
    web.add_argument("--tls-proxy-host")
    web.add_argument("--allow-remote", action="store_true")
    web.add_argument("--demo-db", action="store_true", help="isolated demo profile, no business rows")
    web.add_argument("--rotate-token", action="store_true")

    import_sectors = sub.add_parser("import-sectors")
    import_sectors.add_argument("--db", required=True)
    import_sectors.add_argument("--sectors", required=True)
    import_sectors.add_argument("--members", required=True)
    import_sectors.add_argument("--taxonomy-version", default="v1")
    import_sectors.add_argument("--source", required=True)
    import_sectors.add_argument("--valid-from", required=True)

    analyze_sectors = sub.add_parser("analyze-sectors")
    analyze_sectors.add_argument("--db", required=True)
    analyze_sectors.add_argument("--as-of", required=True)
    analyze_sectors.add_argument("--fundamentals", default=None,
                                 help="JSON file: {sector_id: 0|1|2} manual fundamentals")
    analyze_sectors.add_argument("--manual-flags", default=None,
                                 help="JSON file: {sector_id: {logic_invalidated: bool, ...}}")
    analyze_sectors.add_argument("--weekly-review", action="store_true")

    industry_profile = sub.add_parser(
        "industry-profile",
        help="inspect industry evidence requirements without opening a database",
    )
    mode = industry_profile.add_mutually_exclusive_group(required=True)
    mode.add_argument("--list", action="store_true")
    mode.add_argument("--industry")
    industry_profile.add_argument(
        "--stock-type",
        choices=("value", "stable_growth", "growth", "cycle", "theme", "turnaround"),
    )
    industry_profile.add_argument("--config")
    industry_profile.add_argument("--json", action="store_true")

    from . import research_cli
    research_cli.register(sub)

    macro = sub.add_parser("macro", help="read-only macro analysis projections")
    macro_sub = macro.add_subparsers(dest="macro_command", required=True)
    macro_list = macro_sub.add_parser("list")
    macro_list.add_argument("--db", required=True)
    macro_list.add_argument("--json", action="store_true")
    macro_latest = macro_sub.add_parser("latest")
    macro_latest.add_argument("--db", required=True)
    macro_latest.add_argument("--series", required=True)
    macro_latest.add_argument("--as-of", required=True)
    macro_latest.add_argument("--json", action="store_true")
    macro_state = macro_sub.add_parser("state")
    macro_state.add_argument("--db", required=True)
    macro_state.add_argument("--as-of")
    macro_state.add_argument("--json", action="store_true")
    macro_transmission = macro_sub.add_parser("transmission")
    macro_transmission.add_argument("--db", required=True)
    macro_transmission.add_argument("--market", required=True)
    macro_transmission.add_argument("--as-of")
    macro_transmission.add_argument("--json", action="store_true")
    macro_scenarios = macro_sub.add_parser("scenarios")
    macro_scenarios.add_argument("--db", required=True)
    macro_scenarios.add_argument("--status")
    macro_scenarios.add_argument("--json", action="store_true")

    backtest = sub.add_parser("backtest", help="run framework backtest or audit data readiness")
    backtest_sub = backtest.add_subparsers(dest="backtest_command", required=True)
    synthetic = backtest_sub.add_parser("synthetic", help="run deterministic synthetic framework validation")
    synthetic.add_argument("--out", required=True)
    audit = backtest_sub.add_parser("audit-ledger", help="read-only aggregate audit of a ledger database")
    audit.add_argument("--db", required=True)
    audit.add_argument("--out", required=True)
    input_audit = backtest_sub.add_parser("input-audit", help="import broker exports into a temporary copy and audit readiness")
    input_audit.add_argument("--db", required=True)
    input_audit.add_argument("--holdings", required=True)
    input_audit.add_argument("--as-of", required=True)
    input_audit.add_argument("--statement", action="append", default=[])
    input_audit.add_argument("--out", required=True)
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
        normalized = mainland(symbol, 0, item.get("exchange"))
        if normalized in positions:
            raise ValueError("duplicate opening position")
        positions[normalized] = Position(
            symbol=normalized,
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


def _execute_industry_profile(args: argparse.Namespace) -> None:
    registry = load_industry_profiles(args.config)
    if args.list:
        profiles = [
            {
                "profile_id": profile.profile_id,
                "name": profile.name,
                "aliases": list(profile.aliases),
                "stock_types": list(profile.stock_types),
                "valuation_candidates": list(profile.valuation_models),
                "template_version": profile.profile_version,
            }
            for profile in registry.profiles.values()
        ]
        profiles.sort(key=lambda item: str(item["profile_id"]))
        payload = {
            "status": "ready",
            "template_sha256": registry.content_sha256,
            "profiles": profiles,
        }
        if args.json:
            _print_json(payload)
        else:
            for profile in profiles:
                print(
                    f"{profile['profile_id']}: {profile['name']} "
                    f"({', '.join(profile['valuation_candidates'])})"
                )
        return

    resolution = resolve_industry_profile(
        registry,
        args.industry or "",
        args.stock_type,
    )
    payload = required_industry_evidence(resolution)
    if args.json:
        _print_json(payload)
    else:
        print(f"status={payload['status']}")
        if payload.get("profile_id"):
            print(f"profile_id={payload['profile_id']}")
            print(
                "valuation_candidates="
                + ",".join(str(item) for item in payload["valuation_candidates"])
            )
        if payload["reason_codes"]:
            print("reason_codes=" + ",".join(payload["reason_codes"]))
    if resolution.status != "resolved":
        raise ValueError(", ".join(resolution.reason_codes))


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
                datetime.now(timezone.utc).isoformat(),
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


def _execute(args: argparse.Namespace) -> None:
    if args.command=="export-wealth":
        from .household_export import export
        export(args)
        return
    if args.command == "init":
        conn = connect(args.db)
        try:
            initialize(conn, originals=args.originals)
        finally:
            conn.close()
        print(f"initialized db={Path(args.db).expanduser().resolve()} schema_version={SCHEMA_VERSION}")
        return

    if args.command == "web":
        from contextlib import closing
        from .web.app import create_app
        from .web.deps import DatabasePool
        from .web.security import TokenFile

        if args.host not in {"127.0.0.1", "localhost", "::1"} and not args.allow_remote:
            raise ValueError(
                "binding a non-loopback host requires --allow-remote and a TLS reverse proxy"
            )
        db_path = Path(args.db).expanduser().resolve()
        if args.research_write and (args.read_only or args.allow_remote or args.demo_db or args.disable_cockpit):
            raise ValueError("--research-write requires the local private cockpit in write mode")
        if args.allow_remote:
            if (
                args.host not in {"127.0.0.1", "::1"}
                or not args.tls_proxy_host
                or not args.remote_account
                or args.demo_db
            ):
                raise ValueError("remote requires loopback, --tls-proxy-host and --remote-account")
            args.read_only = True
        if args.demo_db:
            args.read_only = True
        if args.research_write and not db_path.is_file():
            raise ValueError("initialize the ledger before starting the research workbench")
        create_new = not args.read_only and not db_path.exists()
        startup = connect(db_path) if create_new else DatabasePool(db_path).connect()
        try:
            if create_new:
                initialize(startup)
            problems = validate_schema(startup)
            if problems:
                raise ValueError(
                    "database is not initialized: " + "; ".join(problems)
                )
        finally:
            startup.close()
        prefix = "remote_restricted-" if args.allow_remote else "demo-" if args.demo_db else ""
        if args.research_write:
            prefix = "research-writer-"
        if args.research_db:
            if args.allow_remote or args.demo_db:
                raise ValueError("research-db requires local profile")
            with closing(DatabasePool(args.research_db).connect()) as research:
                if validate_schema(research):
                    raise ValueError("initialize the research database first")
        token_file = TokenFile(db_path.parent / (prefix + "web-token"))
        bootstrap_token = token_file.rotate() if args.rotate_token else token_file.ensure()
        app = create_app(
            db_path=db_path,
            host=args.host,
            port=args.port,
            read_only=args.read_only,
            research_write=args.research_write,
            allow_remote=args.allow_remote,
            disable_cockpit=args.disable_cockpit,
            demo=args.demo_db,
            research_db=args.research_db,
            remote_accounts=tuple(args.remote_account),
            remote_host=args.tls_proxy_host,
            bootstrap_token=bootstrap_token,
        )
        import uvicorn

        print(
            f"ledger web listening on http://{args.host}:{args.port} "
            f"(bootstrap token file: {token_file.path})"
        )
        uvicorn.run(
            app,
            host=args.host,
            port=args.port,
            workers=1,
            log_level="warning",
            proxy_headers=args.allow_remote,
            forwarded_allow_ips="127.0.0.1,::1",
        )
        return

    if args.command == "research":
        from .research_cli import execute
        try:
            result = execute(args)
            if isinstance(result, str):
                print(result)
            else:
                _print_json(result)
        except (ValueError, OSError, AppError) as exc:
            _print_json({"status": "error", "reason": str(exc)})
            raise SystemExit(1) from exc
        return

    if args.command == "industry-profile":
        _execute_industry_profile(args)
        return

    if args.command == "macro":
        conn = _open_initialized(args.db)
        try:
            try:
                if args.macro_command == "list":
                    payload = macro_queries.list_series(conn)
                elif args.macro_command == "latest":
                    payload = macro_queries.latest_series(conn, args.series, args.as_of)
                elif args.macro_command == "state":
                    payload = macro_queries.state(conn, args.as_of)
                elif args.macro_command == "transmission":
                    payload = macro_queries.transmission(conn, args.market, args.as_of)
                elif args.macro_command == "scenarios":
                    payload = macro_queries.scenarios(conn, args.status)
                else:
                    raise ValueError(f"unsupported macro command: {args.macro_command}")
            except AppError:
                raise
            except Exception as exc:  # noqa: BLE001 - adapter boundary
                raise from_exception(exc) from exc
            if args.json:
                _print_json(payload)
            elif args.macro_command == "list":
                for item in payload["series"]:
                    print(f"{item['series_id']}\t{item['unit']}\t{item['latest_period'] or '-'}")
            else:
                _print_json(payload)
        finally:
            conn.close()
        return

    if args.command == "backtest":
        if args.backtest_command == "synthetic":
            result = run_backtest(synthetic_request())
            paths = write_backtest_reports(result, args.out)
            _print_json({
                "run_id": result.run_id,
                "status": result.status,
                "report_dir": str(Path(args.out).expanduser().resolve()),
                "files": [path.name for path in paths],
                "issues": [issue.to_dict() for issue in result.issues],
            })
        elif args.backtest_command == "audit-ledger":
            audit = audit_ledger_database(args.db)
            out = Path(args.out).expanduser().resolve()
            out.mkdir(parents=True, exist_ok=True)
            target = out / "ledger-audit.json"
            _write_json(target, audit.to_dict())
            _print_json(audit.to_dict())
        elif args.backtest_command == "input-audit":
            payload = audit_input_files(
                args.db,
                args.holdings,
                args.as_of,
                args.statement,
            )
            out = Path(args.out).expanduser().resolve()
            out.mkdir(parents=True, exist_ok=True)
            _write_json(out / "input-audit.json", payload)
            _print_json(payload)
        else:
            raise ValueError(f"unsupported backtest command: {args.backtest_command}")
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
        elif args.command == "import-calendar":
            from .app.calendar import import_calendar_csv

            count = import_calendar_csv(conn, Path(args.file).read_bytes(), source=args.source,
                                        verification_status=args.verification_status)
            _print_json({"rows": count, "verification_status": args.verification_status})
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
            from .app.commands.decisions import FreezeDecisionCommand, freeze_decision
            from .app.ports import Actor, SystemClock

            declared = None if args.received_at is None else datetime.fromisoformat(args.received_at.replace("Z", "+00:00"))
            if declared is not None and declared.tzinfo is None:
                raise ValueError("--received-at must include a timezone")
            result = freeze_decision(
                conn, SystemClock(), FreezeDecisionCommand(Path(args.file).expanduser().read_bytes(), Actor("local-cli"), declared),
            )
            _print_json({**result.to_dict(), "received_at": result.received_at.isoformat(),
                         "orders": [asdict(order) for order in result.orders]})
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
        elif args.command == "import-sectors":
            from .app.commands import analysis as analysis_commands
            from .app.ports import Actor, SystemClock

            sectors_count, members_count = analysis_commands.import_sectors(
                conn,
                SystemClock(),
                analysis_commands.ImportSectorsCommand(
                    sectors_data=Path(args.sectors).read_bytes(),
                    members_data=Path(args.members).read_bytes(),
                    taxonomy_version=args.taxonomy_version,
                    source=args.source,
                    valid_from=_canonical_date(args.valid_from, "valid_from"),
                    actor=Actor("local"),
                ),
            )
            print(f"sectors={sectors_count} members={members_count}")
        elif args.command == "analyze-sectors":
            from .app.commands import analysis as analysis_commands
            from .app.ports import Actor, SystemClock

            fundamentals = {}
            if args.fundamentals:
                fundamentals = json.loads(Path(args.fundamentals).read_text(encoding="utf-8"))
            manual = {}
            if args.manual_flags:
                manual = json.loads(Path(args.manual_flags).read_text(encoding="utf-8"))
            outcomes = analysis_commands.analyze_sectors(
                conn,
                SystemClock(),
                analysis_commands.AnalyzeSectorsCommand(
                    as_of=_canonical_date(args.as_of, "as_of"),
                    fundamentals=fundamentals,
                    manual=manual,
                    weekly_review=args.weekly_review,
                    actor=Actor("local"),
                ),
            )
            _print_json({
                outcome.sector_id: outcome.to_dict()
                for outcome in outcomes.values()
            })
        elif args.command == "validate":
            validation = validation_result(conn)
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
    except AppError as exc:
        if argv and argv[0] == "macro" and "--json" in argv:
            print(json.dumps({
                "code": exc.code,
                "detail": exc.message,
                "status": exc.http_status,
            }, ensure_ascii=False, sort_keys=True))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
