from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Mapping, Sequence

from .comparison import _SCORING_REASON_CODES as _MANIFEST_REASON_CODES
from .comparison_models import TRACKS
from .locks import exclusive_lock


COMPARISON_OUTPUT_FILES = (
    "comparison-summary.json",
    "track-summary.csv",
    "daily-equity.csv",
    "comparison-events.csv",
    "scorecards.csv",
    "attribution.csv",
    "report.md",
)

_ATTRIBUTION_COMPONENTS = (
    "opening_holding_return",
    "source_sale_timing",
    "target_buy_timing",
    "position_size",
    "security_selection",
    "financing_and_cash_drag",
    "explicit_costs",
)
_SENSITIVE_KEYS = {
    "account",
    "account_id",
    "accountid",
    "broker_account",
    "broker_account_id",
    "shareholder_account",
    "shareholder_id",
    "资金账号",
    "股东账号",
}
_SHADOW_UNAVAILABLE_REASONS = {
    "opening_market_value_missing",
    "shadow_leveraged_opening_unavailable",
}
_AUDIT_TOKEN = re.compile(r"^[A-Za-z0-9_.:/+@-]{1,160}$")
_AUDIT_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_AUDIT_TIMESTAMP = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})$"
)
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_AUDIT_TRACKS = frozenset(("actual", "filtered", "shadow"))
_AUDIT_ACTIONS = frozenset((
    "add", "buy", "cash_buy", "cash_sell", "exit", "financing_buy", "hold",
    "reduce", "repay_debt", "repayment_sell", "sell", "share_change", "trim",
))
_AUDIT_INTENT_SOURCES = frozenset((
    "broker-order-export", "execution-derived-intent", "model", "pretrade-plan",
))
_AUDIT_TRADE_TYPES = frozenset((
    "execution", "long_term", "position", "risk_exit", "swing",
))
_AUDIT_STATUSES = frozenset((
    "allowed", "blocked", "breach", "complete", "compliant", "draft", "fail",
    "failed", "green", "incomplete", "no", "noncompliant", "ok", "pass",
    "passed", "pending", "ready", "red", "rejected", "success", "superseded",
    "unavailable", "unverified", "verified", "violated", "within_limit", "yes",
))


def _json_value(value: object, default: object) -> object:
    if value is None:
        return default
    try:
        parsed = json.loads(str(value))
    except (json.JSONDecodeError, TypeError):
        return default
    return parsed


def _sanitize(value: object, account_id: str) -> object:
    if isinstance(value, Mapping):
        return {
            str(key): _sanitize(child, account_id)
            for key, child in value.items()
            if str(key).strip().lower() not in _SENSITIVE_KEYS
        }
    if isinstance(value, (list, tuple)):
        return [_sanitize(child, account_id) for child in value]
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, str) and account_id:
        return value.replace(account_id, "[redacted-account]")
    return value


def _canonical_json(value: object, *, pretty: bool = False) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        indent=2 if pretty else None,
        separators=None if pretty else (",", ":"),
        sort_keys=True,
    )


def _csv_bytes(fieldnames: Sequence[str], rows: Sequence[Mapping[str, object]]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(fieldnames), extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


def _decimal(value: object) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None


def _run_error_reasons(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    return tuple(dict.fromkeys(
        reason.strip()
        for reason in str(value).split(";")
        if reason.strip()
    ))


def _ratio(numerator: object, denominator: object) -> str:
    left = _decimal(numerator)
    right = _decimal(denominator)
    if left is None or right is None or right == 0:
        return ""
    return str(left / right)


def _load_report_data(
    conn: sqlite3.Connection,
    run_id: str,
    scoring_sha256: str | None,
) -> dict[str, object]:
    run = conn.execute(
        "SELECT run.*, universe.week_start, universe.cutoff_ts AS universe_cutoff_ts, "
        "universe.source_hashes_json, universe.content_sha256 AS universe_content_sha256, "
        "universe.schema_version AS universe_schema_version, "
        "universe.verification_status AS universe_verification_status, rules.rules_sha256 "
        "FROM comparison_runs AS run "
        "JOIN universe_snapshots AS universe ON universe.snapshot_id = run.universe_snapshot_id "
        "JOIN rule_versions AS rules ON rules.rule_id = run.rule_id "
        "WHERE run.run_id = ?",
        (run_id,),
    ).fetchone()
    if run is None:
        raise ValueError(f"unknown comparison run: {run_id}")

    daily = [
        dict(row)
        for row in conn.execute(
            "SELECT track, trade_date, cash, debt, market_value, net_asset, external_flow, "
            "drawdown, complete, missing_data_json FROM comparison_daily_portfolios "
            "WHERE run_id = ? ORDER BY track, trade_date",
            (run_id,),
        )
    ]
    events = [
        dict(row)
        for row in conn.execute(
            "SELECT track, sequence_no, source_type, source_id, intent_source, decision_date, "
            "execution_date, symbol, action, requested_quantity, filled_quantity, "
            "requested_weight, fill_price, gross_amount, commission, stamp_duty, fees, "
            "slippage, execution_status, reason_codes_json, detail_json "
            "FROM comparison_events WHERE run_id = ? ORDER BY track, sequence_no",
            (run_id,),
        )
    ]
    score_hashes = [
        str(row["scoring_sha256"])
        for row in conn.execute(
            "SELECT DISTINCT scoring_sha256 FROM weekly_scorecards "
            "WHERE run_id = ? ORDER BY scoring_sha256",
            (run_id,),
        )
    ]
    if scoring_sha256 is None and len(score_hashes) > 1:
        raise ValueError(
            "ambiguous scoring config for comparison run; pass scoring_sha256"
        )
    if scoring_sha256 is not None and scoring_sha256 not in score_hashes:
        raise ValueError(
            f"scorecards not found for scoring config: {scoring_sha256}"
        )
    selected_score = scoring_sha256 or (score_hashes[0] if score_hashes else None)
    scorecards: list[dict[str, object]] = []
    if selected_score is not None:
        scorecards = [
            dict(row)
            for row in conn.execute(
                "SELECT track, week_start, process_score, risk_score, execution_score, "
                "total_score, evidence_completeness, comparable, component_json, "
                "unavailable_json, performance_json, scoring_sha256, report_version, created_at "
                "FROM weekly_scorecards WHERE run_id = ? AND scoring_sha256 = ? ORDER BY track",
                (run_id, selected_score),
            )
        ]
    snapshot_dates = (str(run["opening_snapshot_date"]), str(run["date_to"]))
    snapshot_headers = [
        dict(row)
        for row in conn.execute(
            "SELECT as_of_date, verification_status FROM account_snapshots "
            "WHERE account_id = ? AND as_of_date IN (?, ?) ORDER BY as_of_date",
            (run["account_id"], *snapshot_dates),
        )
    ]
    snapshot_positions: list[dict[str, object]] = []
    if {row["as_of_date"] for row in snapshot_headers} == set(snapshot_dates):
        snapshot_positions = [
            dict(row)
            for row in conn.execute(
                "SELECT as_of_date, symbol, quantity, verification_status "
                "FROM account_snapshot_positions WHERE account_id = ? "
                "AND as_of_date IN (?, ?) ORDER BY symbol, as_of_date",
                (run["account_id"], *snapshot_dates),
            )
        ]
    return {
        "run": dict(run),
        "daily": daily,
        "events": events,
        "scorecards": scorecards,
        "snapshot_headers": snapshot_headers,
        "snapshot_positions": snapshot_positions,
    }


def _audit_hash(value: object) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _audit_token(value: object) -> str | None:
    if not isinstance(value, str) or not _AUDIT_TOKEN.fullmatch(value):
        return None
    return value


def _audit_identifier(value: object) -> str | None:
    if value is None:
        return None
    token = _audit_token(value)
    return token if token is not None else f"sha256:{_audit_hash(value)}"


def _audit_opaque_identifier(value: object) -> str | None:
    return None if value is None else f"sha256:{_audit_hash(value)}"


def _audit_enum(value: object, allowed: frozenset[str]) -> str | None:
    return str(value) if isinstance(value, str) and value in allowed else None


def _audit_date(value: object) -> str | None:
    return str(value) if isinstance(value, str) and _AUDIT_DATE.fullmatch(value) else None


def _audit_timestamp(value: object) -> str | None:
    return (
        str(value)
        if isinstance(value, str) and _AUDIT_TIMESTAMP.fullmatch(value)
        else None
    )


def _audit_decimal(value: object) -> str | None:
    number = _decimal(value)
    return None if number is None else str(number)


def _manifest_order_projection(value: object) -> dict[str, object]:
    if not isinstance(value, Mapping):
        return {}
    result: dict[str, object] = {}
    for key in ("decision_id", "batch_id"):
        projected = _audit_opaque_identifier(value.get(key))
        if projected is not None:
            result[key] = projected
    symbol = _audit_identifier(value.get("symbol"))
    if symbol is not None:
        result["symbol"] = symbol
    for key, allowed in (
        ("track", _AUDIT_TRACKS),
        ("action", _AUDIT_ACTIONS),
        ("trade_type", _AUDIT_TRADE_TYPES),
        ("permission", _AUDIT_STATUSES),
        ("verification_status", _AUDIT_STATUSES),
    ):
        projected = _audit_enum(value.get(key), allowed)
        if projected is not None:
            result[key] = projected
    for key in ("valid_from", "valid_until"):
        projected = _audit_date(value.get(key))
        if projected is not None:
            result[key] = projected
    sequence_no = value.get("sequence_no")
    if type(sequence_no) is int:
        result["sequence_no"] = sequence_no
    for key in (
        "target_weight",
        "max_weight",
        "risk_budget_r",
        "stress_stop_price",
        "max_open_gap_pct",
    ):
        projected = _audit_decimal(value.get(key))
        if projected is not None:
            result[key] = projected
    evidence_ids = value.get("evidence_snapshot_ids")
    if isinstance(evidence_ids, (list, tuple)):
        result["evidence_snapshot_ids"] = [
            projected
            for item in evidence_ids
            if (projected := _audit_opaque_identifier(item)) is not None
        ]
    reasons = value.get("reason_codes")
    if isinstance(reasons, (list, tuple)):
        result["reason_codes"] = [
            str(item)
            if isinstance(item, str) and item in _MANIFEST_REASON_CODES
            else f"sha256:{_audit_hash(item)}"
            for item in reasons
        ]
    logic_present = value.get("logic_invalidation_present")
    if type(logic_present) is bool:
        result["logic_invalidation_present"] = logic_present
    if value.get("logic_invalidation") is not None:
        result["logic_invalidation_sha256"] = _audit_hash(
            value["logic_invalidation"]
        )
    return result


def _manifest_evidence_projection(value: object) -> dict[str, object]:
    if not isinstance(value, Mapping):
        return {}
    result: dict[str, object] = {}
    projected = _audit_opaque_identifier(value.get("snapshot_id"))
    if projected is not None:
        result["snapshot_id"] = projected
    for key in ("payload_sha256", "source_sha256"):
        projected = _audit_identifier(value.get(key))
        if projected is not None:
            result[key] = projected
    projected = _audit_date(value.get("as_of_date"))
    if projected is not None:
        result["as_of_date"] = projected
    projected = _audit_timestamp(value.get("available_at"))
    if projected is not None:
        result["available_at"] = projected
    projected = _audit_enum(value.get("verification_status"), _AUDIT_STATUSES)
    if projected is not None:
        result["verification_status"] = projected
    scoring = value.get("scoring")
    if isinstance(scoring, Mapping):
        status = _audit_enum(scoring.get("status"), _AUDIT_STATUSES)
        if status is not None:
            result["scoring_status"] = status
        if scoring.get("subchecks") is not None:
            result["scoring_subchecks_sha256"] = _audit_hash(
                scoring["subchecks"]
            )
    return result


def _manifest_batch_projection(value: object) -> dict[str, object] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        return None
    result: dict[str, object] = {}
    batch_id = _audit_opaque_identifier(value.get("batch_id"))
    if batch_id is not None:
        result["batch_id"] = batch_id
    intent_source = _audit_enum(value.get("intent_source"), _AUDIT_INTENT_SOURCES)
    if intent_source is not None:
        result["intent_source"] = intent_source
    for key in ("as_of_date", "next_session_date"):
        projected = _audit_date(value.get(key))
        if projected is not None:
            result[key] = projected
    for key in ("cutoff_ts", "execution_cutoff_ts"):
        projected = _audit_timestamp(value.get(key))
        if projected is not None:
            result[key] = projected
    for key in ("verification_status", "status"):
        projected = _audit_enum(value.get(key), _AUDIT_STATUSES)
        if projected is not None:
            result[key] = projected
    orders = value.get("orders")
    if isinstance(orders, (list, tuple)):
        result["orders"] = [_manifest_order_projection(item) for item in orders]
    evidence = value.get("evidence")
    if isinstance(evidence, (list, tuple)):
        result["evidence"] = [
            _manifest_evidence_projection(item) for item in evidence
        ]
    return result


def _scoring_manifest_projection(
    value: object,
    source_id: object,
) -> dict[str, object]:
    manifest = value if isinstance(value, Mapping) else {}
    source_hash = str(source_id) if isinstance(source_id, str) else ""
    result: dict[str, object] = {
        "manifest_sha256": (
            source_hash if _SHA256.fullmatch(source_hash) else _audit_hash(manifest)
        )
    }
    manifest_version = manifest.get("manifest_version")
    if type(manifest_version) is int:
        result["manifest_version"] = manifest_version
    for key in ("input_sha256", "week_start"):
        projected = _audit_identifier(manifest.get(key))
        if projected is not None:
            result[key] = projected
    tolerance = _audit_decimal(manifest.get("attribution_tolerance_cny"))
    if tolerance is not None:
        result["attribution_tolerance_cny"] = tolerance
    trading_dates = manifest.get("trading_dates")
    if isinstance(trading_dates, (list, tuple)):
        result["trading_dates"] = [
            str(item)
            for item in trading_dates
            if isinstance(item, str) and _AUDIT_DATE.fullmatch(item)
        ]
    benchmarks = manifest.get("benchmark_symbols")
    if isinstance(benchmarks, (list, tuple)):
        result["benchmark_symbols"] = [
            projected
            for item in benchmarks
            if (projected := _audit_identifier(item)) is not None
        ]
    adjustments = manifest.get("price_adjustments")
    if isinstance(adjustments, Mapping):
        result["price_adjustments"] = {
            projected_key: projected_value
            for key, value in adjustments.items()
            if (projected_key := _audit_identifier(key)) is not None
            if (projected_value := _audit_identifier(value)) is not None
        }
    if manifest.get("price_bars") is not None:
        result["price_bars_sha256"] = _audit_hash(manifest["price_bars"])
    plans = manifest.get("plans")
    if isinstance(plans, Mapping):
        result["plans"] = {
            day: {
                track: _manifest_batch_projection(by_track.get(track))
                for track in ("actual", "filtered", "shadow")
                if track in by_track
            }
            for day, by_track in plans.items()
            if isinstance(day, str)
            and _AUDIT_DATE.fullmatch(day)
            and isinstance(by_track, Mapping)
        }
    return result


def _normalized_rows(data: Mapping[str, object]) -> dict[str, object]:
    run = dict(data["run"])
    account_id = str(run["account_id"])
    run["error"] = _sanitize(run.get("error"), account_id)
    daily: list[dict[str, object]] = []
    for raw in data["daily"]:
        row = dict(raw)
        missing = _sanitize(_json_value(row.pop("missing_data_json"), []), account_id)
        row["missing_data"] = missing
        daily.append(row)
    events: list[dict[str, object]] = []
    for raw in data["events"]:
        row = dict(raw)
        reason_codes = _json_value(row.pop("reason_codes_json"), [])
        detail = _json_value(row.pop("detail_json"), {})
        if row.get("source_type") == "scoring_manifest":
            projection = _scoring_manifest_projection(detail, row.get("source_id"))
            row["source_type"] = "scoring_manifest"
            row["source_id"] = projection["manifest_sha256"]
            row["intent_source"] = "comparison_manifest"
            row["decision_date"] = _audit_date(row.get("decision_date"))
            row["execution_date"] = _audit_date(row.get("execution_date"))
            row["symbol"] = None
            row["action"] = "scoring_manifest"
            for key in (
                "requested_quantity",
                "filled_quantity",
                "requested_weight",
                "fill_price",
                "gross_amount",
                "commission",
                "stamp_duty",
                "fees",
                "slippage",
            ):
                row[key] = _audit_decimal(row.get(key))
            row["execution_status"] = (
                _audit_enum(row.get("execution_status"), _AUDIT_STATUSES)
                or "unavailable"
            )
            row["reason_codes"] = []
            row["detail"] = projection
        else:
            row["reason_codes"] = _sanitize(reason_codes, account_id)
            row["detail"] = _sanitize(detail, account_id)
        events.append(row)
    scorecards: list[dict[str, object]] = []
    for raw in data["scorecards"]:
        row = dict(raw)
        row["components"] = _sanitize(
            _json_value(row.pop("component_json"), {}), account_id
        )
        row["unavailable"] = _sanitize(
            _json_value(row.pop("unavailable_json"), []), account_id
        )
        row["performance"] = _sanitize(
            _json_value(row.pop("performance_json"), {}), account_id
        )
        scorecards.append(row)
    return {
        "run": run,
        "daily": daily,
        "events": events,
        "scorecards": scorecards,
        "snapshot_headers": list(data["snapshot_headers"]),
        "snapshot_positions": list(data["snapshot_positions"]),
    }


def _holdings_quantity_changes(
    run: Mapping[str, object],
    daily: Sequence[Mapping[str, object]],
    events: Sequence[Mapping[str, object]],
    headers: Sequence[Mapping[str, object]],
    positions: Sequence[Mapping[str, object]],
) -> tuple[bool, bool, list[dict[str, object]]]:
    opening_date = str(run["opening_snapshot_date"])
    closing_date = str(run["date_to"])
    if {str(row["as_of_date"]) for row in headers} != {opening_date, closing_date}:
        return False, False, []
    headers_verified = all(
        str(row.get("verification_status")) == "verified" for row in headers
    )
    quantities: dict[str, dict[str, Decimal]] = {}
    position_verification: dict[str, dict[str, bool]] = {}
    for row in positions:
        quantity = _decimal(row["quantity"])
        if quantity is None:
            continue
        symbol = str(row["symbol"])
        day = str(row["as_of_date"])
        quantities.setdefault(symbol, {})[day] = quantity
        position_verification.setdefault(symbol, {})[day] = (
            str(row.get("verification_status")) == "verified"
        )
    actual_rows = [row for row in daily if row["track"] == "actual"]
    executions_complete = bool(actual_rows) and all(bool(row["complete"]) for row in actual_rows)
    event_deltas: dict[str, Decimal] = {}
    unexplained_symbols: set[str] = set()
    increases = {"add", "buy", "cash_buy", "financing_buy"}
    decreases = {"cash_sell", "exit", "reduce", "repayment_sell", "sell"}
    for row in events:
        if row["track"] != "actual" or row["execution_status"] not in {"filled", "partial"}:
            continue
        symbol = row.get("symbol")
        if symbol is None:
            continue
        action = str(row["action"])
        quantity = _decimal(row.get("filled_quantity"))
        if action == "share_change" and quantity is None:
            unexplained_symbols.add(str(symbol))
            continue
        if quantity is None:
            continue
        if action == "share_change":
            delta = quantity
        elif action in increases:
            delta = abs(quantity)
        elif action in decreases:
            delta = -abs(quantity)
        else:
            delta = Decimal("0")
        event_deltas[str(symbol)] = event_deltas.get(str(symbol), Decimal("0")) + delta
    changes: list[dict[str, object]] = []
    for symbol in sorted(quantities):
        opening = quantities[symbol].get(opening_date, Decimal("0"))
        closing = quantities[symbol].get(closing_date, Decimal("0"))
        change = closing - opening
        if change == 0:
            continue
        symbol_verified = headers_verified and all(
            position_verification.get(symbol, {}).get(day, True)
            for day in (opening_date, closing_date)
        )
        explained = (
            symbol_verified
            and executions_complete
            and symbol not in unexplained_symbols
            and event_deltas.get(symbol, Decimal("0")) == change
        )
        changes.append({
            "symbol": symbol,
            "opening_quantity": str(opening),
            "closing_quantity": str(closing),
            "quantity_change": str(change),
            "verified": symbol_verified,
            "explanation_status": (
                "explained"
                if explained
                else "unexplained"
                if symbol_verified
                else "unexplained_unverified"
            ),
        })
    snapshots_verified = headers_verified and all(
        verified
        for by_date in position_verification.values()
        for verified in by_date.values()
    )
    return True, snapshots_verified and all(
        bool(row["verified"]) for row in changes
    ), changes


def _discipline_comparison_reasons(
    cards_by_track: Mapping[str, Mapping[str, object]],
) -> list[str]:
    if all(bool(cards_by_track.get(track, {}).get("comparable", 0)) for track in ("actual", "shadow")):
        return []
    reasons: list[str] = []
    for track in ("actual", "shadow"):
        card = cards_by_track.get(track)
        if card is None:
            reasons.append(f"scorecard_missing:{track}")
            continue
        unavailable = card.get("unavailable")
        if card.get("total_score") in (None, ""):
            if isinstance(unavailable, (list, tuple)) and unavailable:
                reasons.extend(
                    f"scorecard_unavailable:{track}:{item}"
                    for item in unavailable
                )
            else:
                reasons.append(f"scorecard_total_unavailable:{track}")
        elif not bool(card.get("comparable", 0)) and isinstance(unavailable, (list, tuple)):
            reasons.extend(
                f"scorecard_unavailable:{track}:{item}"
                for item in unavailable
            )
    if reasons:
        return sorted(set(reasons))
    completeness = ":".join(
        f"{track}={cards_by_track[track].get('evidence_completeness', '')}"
        for track in ("actual", "shadow")
    )
    return [f"evidence_completeness_below_configured_threshold:{completeness}"]


def _track_status(
    track: str,
    daily: Sequence[Mapping[str, object]],
    missing: Sequence[str],
) -> str:
    rows = [row for row in daily if row["track"] == track]
    if not rows:
        return "incomplete" if missing and track in {"actual", "hold"} else "unavailable"
    if track == "shadow" and _SHADOW_UNAVAILABLE_REASONS.intersection(missing):
        return "unavailable"
    return "success" if all(bool(row["complete"]) for row in rows) else "incomplete"


def _report_model(data: Mapping[str, object]) -> dict[str, object]:
    run = dict(data["run"])
    daily = list(data["daily"])
    events = list(data["events"])
    cards = list(data["scorecards"])
    snapshot_headers = list(data["snapshot_headers"])
    snapshot_positions = list(data["snapshot_positions"])
    cards_by_track = {str(card["track"]): card for card in cards}
    missing: dict[str, list[str]] = {}
    statuses: dict[str, str] = {}
    track_rows: list[dict[str, object]] = []
    score_rows: list[dict[str, object]] = []
    attribution_rows: list[dict[str, object]] = []
    run_error_reasons = _run_error_reasons(run.get("error"))

    for track in TRACKS:
        track_daily = [row for row in daily if row["track"] == track]
        missing_values = sorted(set(run_error_reasons) | {
            str(reason)
            for row in track_daily
            for reason in row["missing_data"]
        })
        missing[track] = missing_values
        statuses[track] = _track_status(track, daily, missing_values)
        ending = track_daily[-1] if track_daily else {}
        card = cards_by_track.get(track, {})
        performance = card.get("performance")
        if not isinstance(performance, Mapping):
            performance = {}
        components = card.get("components")
        if not isinstance(components, Mapping):
            components = {}
        applied_caps = components.get("applied_caps", [])
        if not isinstance(applied_caps, (list, tuple)):
            applied_caps = []
        track_rows.append({
            "track": track,
            "status": statuses[track],
            "performance_available": bool(performance.get("available", False)),
            "time_weighted_return": performance.get("time_weighted_return", ""),
            "maximum_drawdown": performance.get("maximum_drawdown", ""),
            "ending_net_asset": performance.get("ending_net_asset", ending.get("net_asset", "")),
            "cash": ending.get("cash", ""),
            "debt": ending.get("debt", ""),
            "cash_ratio": _ratio(ending.get("cash"), ending.get("net_asset")),
            "debt_ratio": _ratio(ending.get("debt"), ending.get("net_asset")),
            "turnover": performance.get("turnover", ""),
            "evidence_completeness": card.get("evidence_completeness", ""),
            "discipline_comparable": bool(card.get("comparable", 0)),
            "total_score": card.get("total_score", ""),
            "applied_caps": "|".join(str(item) for item in applied_caps),
            "missing_data": "|".join(missing_values),
        })
        score_rows.append({
            "track": track,
            "process_score": card.get("process_score", ""),
            "risk_score": card.get("risk_score", ""),
            "execution_score": card.get("execution_score", ""),
            "total_score": card.get("total_score", ""),
            "evidence_completeness": card.get("evidence_completeness", ""),
            "comparable": bool(card.get("comparable", 0)),
            "applied_caps": "|".join(str(item) for item in applied_caps),
            "unavailable": "|".join(str(item) for item in card.get("unavailable", [])),
            "scoring_sha256": card.get("scoring_sha256", ""),
            "report_version": card.get("report_version", ""),
        })
        attribution = performance.get("attribution")
        if not isinstance(attribution, Mapping):
            attribution = {}
        attribution_components = attribution.get("components")
        if not isinstance(attribution_components, Mapping):
            attribution_components = {}
        attribution_rows.append({
            "track": track,
            "available": bool(attribution.get("available", False)),
            "complete": bool(attribution.get("complete", False)),
            **{
                name: attribution_components.get(name, "")
                for name in _ATTRIBUTION_COMPONENTS
            },
            "active_excess_pnl": attribution.get("active_excess_pnl", ""),
            "residual": attribution.get("residual", ""),
            "tolerance_cny": attribution.get("tolerance_cny", ""),
            "unavailable": "|".join(
                str(item) for item in attribution.get("unavailable", [])
            ),
        })

    event_rows = []
    for row in events:
        event_rows.append({
            **{key: value for key, value in row.items() if key not in {"reason_codes", "detail"}},
            "reason_codes": _canonical_json(row["reason_codes"]),
            "detail": _canonical_json(row["detail"]),
        })

    scorecard_summary: dict[str, object] = {}
    for track, card in cards_by_track.items():
        components = card.get("components")
        if not isinstance(components, Mapping):
            components = {}
        caps = components.get("applied_caps", [])
        scorecard_summary[track] = {
            "process_score": card.get("process_score"),
            "risk_score": card.get("risk_score"),
            "execution_score": card.get("execution_score"),
            "total_score": card.get("total_score"),
            "evidence_completeness": card.get("evidence_completeness"),
            "comparable": bool(card.get("comparable", 0)),
            "applied_caps": list(caps) if isinstance(caps, (list, tuple)) else [],
            "capped_totals": components.get("capped_totals", {}),
            "unavailable": card.get("unavailable", []),
        }
    identity_card = cards_by_track.get("actual", cards[0] if cards else {})
    source_hashes = _json_value(run["source_hashes_json"], {})
    cost_model = _json_value(run["cost_model_json"], {})
    cost_hash = hashlib.sha256(str(run["cost_model_json"]).encode("utf-8")).hexdigest()
    (
        holdings_changes_available,
        holdings_changes_verified,
        holdings_changes,
    ) = _holdings_quantity_changes(
        run, daily, events, snapshot_headers, snapshot_positions
    )
    comparison_reasons = _discipline_comparison_reasons(cards_by_track)
    summary = {
        "run_id": run["run_id"],
        "date_from": run["date_from"],
        "date_to": run["date_to"],
        "week_start": run["week_start"],
        "sample_label": run["sample_label"],
        "status": run["status"],
        "completed_at": run["completed_at"],
        "source_hashes": {
            "comparison_input_sha256": run["input_sha256"],
            "opening_state_sha256": run["opening_state_sha256"],
            "universe_content_sha256": run["universe_content_sha256"],
            "universe_sources": source_hashes,
            "cost_model_sha256": cost_hash,
            "scoring_sha256": identity_card.get("scoring_sha256"),
        },
        "versions": {
            "rule_id": run["rule_id"],
            "rules_sha256": run["rules_sha256"],
            "universe_snapshot_id": run["universe_snapshot_id"],
            "universe_schema_version": run["universe_schema_version"],
            "scoring_report_version": identity_card.get("report_version"),
        },
        "frozen_cost_model": cost_model,
        "cutoffs": {
            "universe_cutoff_ts": run["universe_cutoff_ts"],
            "opening_snapshot_date": run["opening_snapshot_date"],
        },
        "track_status": statuses,
        "actual_execution_status": (
            "verified" if statuses["actual"] == "success" else "unverified"
        ),
        "missing_data": missing,
        "run_error_reason_codes": list(run_error_reasons),
        "holdings_quantity_changes_available": holdings_changes_available,
        "holdings_quantity_changes_verified": holdings_changes_verified,
        "holdings_quantity_changes": holdings_changes,
        "scorecards": scorecard_summary,
        "discipline_comparison_available": bool(
            cards_by_track.get("actual", {}).get("comparable", 0)
            and cards_by_track.get("shadow", {}).get("comparable", 0)
        ),
        "discipline_comparison_reason_codes": comparison_reasons,
        "run_error": run["error"],
    }
    return {
        "summary": summary,
        "track_rows": track_rows,
        "daily_rows": daily,
        "event_rows": event_rows,
        "score_rows": score_rows,
        "attribution_rows": attribution_rows,
    }


def _display(value: object) -> str:
    return "-" if value in (None, "") else str(value)


def _markdown(model: Mapping[str, object]) -> str:
    summary = model["summary"]
    tracks = model["track_rows"]
    score_rows = {row["track"]: row for row in model["score_rows"]}
    events = [
        row
        for row in model["event_rows"]
        if row["track"] in {"actual", "filtered", "shadow"}
        and row["source_type"] in {"trade", "decision_order"}
    ]
    attributions = model["attribution_rows"]
    holdings_changes = summary["holdings_quantity_changes"]
    comparable = bool(summary["discipline_comparison_available"])
    comparison_reasons = summary["discipline_comparison_reason_codes"]
    priority = "复核本周冻结输入与下周计划。"
    missing = summary["missing_data"]
    first_missing = next(
        (
            f"{track}: {reasons[0]}"
            for track in TRACKS
            if (reasons := missing.get(track, []))
        ),
        None,
    )
    if first_missing is not None:
        priority = f"补齐并冻结缺失证据：{first_missing}。"
    elif not comparable:
        priority = "修复纪律评分不可比较原因：" + ", ".join(
            str(reason) for reason in comparison_reasons
        ) + "。"

    lines = [
        "# 四轨周度决策对照报告",
        "",
        f"- 运行 ID：`{summary['run_id']}`",
        f"- 区间：`{summary['date_from']}` 至 `{summary['date_to']}`",
        f"- 样本标签：`{summary['sample_label']}`",
        f"- 运行状态：`{summary['status']}`",
        "",
        "## 数据完整性与截止时间",
        "",
        f"- 周度宇宙截止：`{summary['cutoffs']['universe_cutoff_ts']}`",
        f"- 期初快照：`{summary['cutoffs']['opening_snapshot_date']}`",
        f"- 输入哈希：`{summary['source_hashes']['comparison_input_sha256']}`",
        f"- 规则：`{summary['versions']['rule_id']}` / `{summary['versions']['rules_sha256']}`",
        f"- 宇宙：`{summary['versions']['universe_snapshot_id']}` / `{summary['source_hashes']['universe_content_sha256']}`",
        f"- 评分配置：`{_display(summary['versions']['scoring_report_version'])}` / `{_display(summary['source_hashes']['scoring_sha256'])}`",
        f"- 实盘成交完整性：`{summary['actual_execution_status']}`",
        *(
            f"- {track} 缺失/不可用原因：`{', '.join(summary['missing_data'][track]) if summary['missing_data'][track] else '无'}`"
            for track in TRACKS
        ),
        "- 报告仅使用 comparison run 已持久化的净值、事件、manifest 与评分卡；不回读当前行情或当前决策槽。",
        "",
        "## 四轨收益与风险",
        "",
        "| 轨道 | 状态 | TWR | 最大回撤 | 现金比 | 负债比 | 换手率 |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for row in tracks:
        lines.append(
            f"| {row['track']} | {row['status']} | {_display(row['time_weighted_return'])} | "
            f"{_display(row['maximum_drawdown'])} | {_display(row['cash_ratio'])} | "
            f"{_display(row['debt_ratio'])} | {_display(row['turnover'])} |"
        )
    lines.extend([
        "",
        "## 期初至期末持仓数量变化",
        "",
        "| 证券 | 期初数量 | 期末数量 | 数量变化 | 变动已验证 | 解释状态 |",
        "|---|---:|---:|---:|---|---|",
    ])
    if not summary["holdings_quantity_changes_available"]:
        lines.append("| - | - | - | - | false | 两端持仓快照不可用 |")
    elif holdings_changes:
        for row in holdings_changes:
            lines.append(
                f"| {row['symbol']} | {row['opening_quantity']} | {row['closing_quantity']} | "
                f"{row['quantity_change']} | {str(row['verified']).lower()} | "
                f"{row['explanation_status']} |"
            )
    else:
        lines.append(
            "| - | - | - | 0 | "
            f"{str(summary['holdings_quantity_changes_verified']).lower()} | "
            "两端持仓数量无变化 |"
        )
    lines.extend([
        "",
        "## 纪律评分（收益不参与评分）",
        "",
        (
            "- actual 与 shadow 已达到证据阈值，可比较。"
            if comparable
            else "- `not comparable`："
            + ", ".join(str(reason) for reason in comparison_reasons)
            + "；保留可用分项分数，但不作纪律排名。"
        ),
        "",
        "| 轨道 | 流程 | 风险 | 执行 | 总分 | 证据完整度 | 已触发 score caps |",
        "|---|---:|---:|---:|---:|---:|---|",
    ])
    for track in ("actual", "shadow"):
        row = score_rows.get(track, {})
        lines.append(
            f"| {track} | {_display(row.get('process_score'))} | {_display(row.get('risk_score'))} | "
            f"{_display(row.get('execution_score'))} | {_display(row.get('total_score'))} | "
            f"{_display(row.get('evidence_completeness'))} | {_display(row.get('applied_caps'))} |"
        )
    lines.extend([
        "",
        "## 实盘 / 框架过滤 / AI影子逐笔对照",
        "",
        "| 轨道 | 日期 | 证券 | 动作 | 请求数量 | 成交数量 | 状态 | 原因 |",
        "|---|---|---|---|---:|---:|---|---|",
    ])
    if events:
        for row in events:
            lines.append(
                f"| {row['track']} | {_display(row['execution_date'])} | {_display(row['symbol'])} | "
                f"{row['action']} | {_display(row['requested_quantity'])} | "
                f"{_display(row['filled_quantity'])} | {row['execution_status']} | "
                f"{_display(row['reason_codes'])} |"
            )
    else:
        lines.append("| - | - | - | - | - | - | - | 本周无已持久化交易事件 |")
    lines.extend([
        "",
        "## 主动交易相对持有不动归因",
        "",
        "| 轨道 | 可用 | 完整 | 主动超额损益 | 残差 | 容差 | 不可用原因 |",
        "|---|---|---|---:|---:|---:|---|",
    ])
    for row in attributions:
        if row["track"] == "hold":
            continue
        lines.append(
            f"| {row['track']} | {str(row['available']).lower()} | {str(row['complete']).lower()} | "
            f"{_display(row['active_excess_pnl'])} | {_display(row['residual'])} | "
            f"{_display(row['tolerance_cny'])} | {_display(row['unavailable'])} |"
        )
    lines.extend([
        "",
        "## 规则观察与候选",
        "",
        "- 本报告不从当前 `rule_experiments` 回填候选；Task 8 的 run 未冻结规则实验快照。已触发的 score caps 仅作为观察，不自动晋级规则。",
        "",
        "## 下周唯一最高优先级动作",
        "",
        f"- {priority}",
        "",
        "## 审计文件",
        "",
    ])
    lines.extend(f"- `{name}`" for name in COMPARISON_OUTPUT_FILES if name != "report.md")
    return "\n".join(lines) + "\n"


def _render_files(data: Mapping[str, object]) -> dict[str, bytes]:
    normalized = _normalized_rows(data)
    model = _report_model(normalized)
    summary = model["summary"]
    account_id = str(normalized["run"]["account_id"])
    safe_summary = _sanitize(summary, account_id)
    daily_rows = [
        {
            **{key: value for key, value in row.items() if key != "missing_data"},
            "missing_data": _canonical_json(row["missing_data"]),
        }
        for row in model["daily_rows"]
    ]
    return {
        "comparison-summary.json": (
            _canonical_json(safe_summary, pretty=True) + "\n"
        ).encode("utf-8"),
        "track-summary.csv": _csv_bytes(
            list(model["track_rows"][0]), model["track_rows"]
        ),
        "daily-equity.csv": _csv_bytes(
            list(daily_rows[0]) if daily_rows else ["track", "trade_date"],
            daily_rows,
        ),
        "comparison-events.csv": _csv_bytes(
            list(model["event_rows"][0])
            if model["event_rows"]
            else ["track", "sequence_no"],
            model["event_rows"],
        ),
        "scorecards.csv": _csv_bytes(
            list(model["score_rows"][0]), model["score_rows"]
        ),
        "attribution.csv": _csv_bytes(
            list(model["attribution_rows"][0]), model["attribution_rows"]
        ),
        "report.md": _markdown(model).encode("utf-8"),
    }


def _absolute_path(value: Path | str) -> Path:
    return Path(os.path.abspath(os.fspath(Path(value).expanduser())))


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _validate_managed_directory(path: Path) -> None:
    if not path.is_dir():
        raise ValueError(f"unexpected report destination files: not a directory: {path}")
    entries = list(path.iterdir())
    names = {entry.name for entry in entries}
    expected = set(COMPARISON_OUTPUT_FILES)
    unexpected = sorted(names - expected)
    missing = sorted(expected - names)
    symlinks = sorted(
        entry.name for entry in entries if entry.name in expected and entry.is_symlink()
    )
    invalid = sorted(
        entry.name for entry in entries if entry.name in expected and not entry.is_file()
    )
    if unexpected or missing or invalid or symlinks:
        details = []
        if unexpected:
            details.append("unexpected=" + ",".join(unexpected))
        if missing:
            details.append("missing=" + ",".join(missing))
        if invalid:
            details.append("not-files=" + ",".join(invalid))
        if symlinks:
            details.append("symlink=" + ",".join(symlinks))
        raise ValueError("unexpected report destination files: " + "; ".join(details))


def _destination_kind(out: Path) -> str:
    if out.is_symlink():
        if not out.exists():
            raise ValueError(f"unexpected report destination files: broken link: {out}")
        _validate_managed_directory(out)
        return "symlink"
    if out.exists():
        _validate_managed_directory(out)
        raise ValueError(
            "report destination migration required: existing normal directory "
            "cannot be atomically replaced"
        )
    return "absent"


def _unused_path(parent: Path, prefix: str) -> Path:
    descriptor, name = tempfile.mkstemp(dir=parent, prefix=prefix)
    os.close(descriptor)
    path = Path(name)
    path.unlink()
    return path


def _stage_pointer(out: Path, generation: Path, prefix: str) -> Path:
    pointer = _unused_path(out.parent, prefix)
    os.symlink(os.path.relpath(generation, out.parent), pointer)
    return pointer


def _stage_bytes(target: Path, content: bytes, prefix: str) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "wb", dir=target.parent, prefix=prefix, delete=False
    ) as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
        return Path(handle.name)


def _stage_journal_backup(target: Path) -> tuple[bool, Path | None]:
    if target.is_symlink():
        backup = _unused_path(target.parent, f".{target.name}.rollback-")
        os.symlink(os.readlink(target), backup)
        return True, backup
    if not target.exists():
        return False, None
    if not target.is_file():
        raise ValueError(f"journal destination is not a file: {target}")
    backup = _unused_path(target.parent, f".{target.name}.rollback-")
    shutil.copy2(target, backup)
    with backup.open("rb") as handle:
        os.fsync(handle.fileno())
    return True, backup


def _stage_generation(
    generation_root: Path,
    rendered: Mapping[str, bytes],
) -> Path:
    if set(rendered) != set(COMPARISON_OUTPUT_FILES):
        raise ValueError("rendered report does not contain exactly seven managed files")
    generation_root.mkdir(parents=True, exist_ok=True)
    generation = Path(tempfile.mkdtemp(dir=generation_root, prefix="generation-"))
    try:
        for name in COMPARISON_OUTPUT_FILES:
            target = generation / name
            with target.open("xb") as handle:
                handle.write(rendered[name])
                handle.flush()
                os.fsync(handle.fileno())
        _validate_managed_directory(generation)
        _fsync_directory(generation)
        return generation
    except Exception:
        shutil.rmtree(generation, ignore_errors=True)
        raise


def _publish_files(
    out: Path,
    rendered: Mapping[str, bytes],
    journal_path: Path | None,
) -> tuple[Path, ...]:
    out.parent.mkdir(parents=True, exist_ok=True)
    destination_kind = _destination_kind(out)
    if journal_path is not None and (
        journal_path == out or out in journal_path.parents
    ):
        raise ValueError("journal path must be outside the managed report directory")

    generation_root = out.parent / f".{out.name}.comparison-generations"
    generation = _stage_generation(generation_root, rendered)
    new_pointer: Path | None = None
    old_pointer: Path | None = None
    legacy_directory: Path | None = None
    staged_journal: Path | None = None
    journal_backup: Path | None = None
    journal_existed = False
    report_published = False
    journal_published = False
    succeeded = False
    try:
        new_pointer = _stage_pointer(
            out, generation, f".{out.name}.comparison-pointer-"
        )
        if destination_kind == "symlink":
            old_pointer = _unused_path(
                out.parent, f".{out.name}.comparison-rollback-"
            )
            os.symlink(os.readlink(out), old_pointer)
        elif destination_kind == "directory":
            legacy_directory = _unused_path(
                generation_root, "legacy-generation-"
            )

        if journal_path is not None:
            staged_journal = _stage_bytes(
                journal_path,
                rendered["report.md"],
                f".{journal_path.name}.staging-",
            )
            journal_existed, journal_backup = _stage_journal_backup(journal_path)

        if legacy_directory is not None:
            os.replace(out, legacy_directory)
        os.replace(new_pointer, out)
        new_pointer = None
        report_published = True
        _validate_managed_directory(out)

        if journal_path is not None and staged_journal is not None:
            os.replace(staged_journal, journal_path)
            staged_journal = None
            journal_published = True
        _fsync_directory(out.parent)
        if journal_path is not None and journal_path.parent != out.parent:
            _fsync_directory(journal_path.parent)
        succeeded = True
        return tuple(out / name for name in COMPARISON_OUTPUT_FILES)
    except Exception as publish_error:
        rollback_errors: list[Exception] = []
        if journal_published and journal_path is not None:
            try:
                if journal_backup is not None:
                    os.replace(journal_backup, journal_path)
                    journal_backup = None
                elif not journal_existed and (journal_path.exists() or journal_path.is_symlink()):
                    journal_path.unlink()
            except Exception as error:
                rollback_errors.append(error)
        try:
            if report_published:
                if destination_kind == "symlink" and old_pointer is not None:
                    os.replace(old_pointer, out)
                    old_pointer = None
                elif destination_kind == "directory" and legacy_directory is not None:
                    if out.exists() or out.is_symlink():
                        out.unlink()
                    os.replace(legacy_directory, out)
                    legacy_directory = None
                elif destination_kind == "absent" and (out.exists() or out.is_symlink()):
                    out.unlink()
            elif destination_kind == "directory" and legacy_directory is not None and legacy_directory.exists():
                os.replace(legacy_directory, out)
                legacy_directory = None
        except Exception as error:
            rollback_errors.append(error)
        if rollback_errors:
            raise RuntimeError(
                "report publication failed and rollback was incomplete: "
                + "; ".join(str(error) for error in rollback_errors)
            ) from publish_error
        raise
    finally:
        for path in (new_pointer, old_pointer, staged_journal, journal_backup):
            if path is not None and (path.exists() or path.is_symlink()):
                path.unlink()
        if not succeeded:
            shutil.rmtree(generation, ignore_errors=True)
            try:
                generation_root.rmdir()
            except OSError:
                pass


def write_comparison_reports(
    conn: sqlite3.Connection,
    run_id: str,
    out_dir: Path | str,
    *,
    scoring_sha256: str | None = None,
    journal_path: Path | str | None = None,
) -> tuple[Path, ...]:
    out = _absolute_path(out_dir)
    journal = None if journal_path is None else _absolute_path(journal_path)
    lock_path = out.parent / f".{out.name}.comparison-report.lock"
    with exclusive_lock(lock_path, 5):
        own_transaction = not conn.in_transaction
        if own_transaction:
            conn.execute("BEGIN")
        try:
            rendered = _render_files(
                _load_report_data(conn, run_id, scoring_sha256)
            )
        finally:
            if own_transaction:
                conn.rollback()
        return _publish_files(out, rendered, journal)
