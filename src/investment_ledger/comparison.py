from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType
from typing import Mapping, Sequence

from .comparison_models import CostModel, DecisionOrder, PriceBar, TRACKS
from .locks import exclusive_lock
from .models import ZERO, Lot, PortfolioState, Position, TradeEvent
from .portfolio import apply_trade
from .replay import classifications_as_of, serialize_state, trade_from_row
from .risk import Rules, evaluate_buy
from .sim_execution import execute_at_open


@dataclass(frozen=True)
class ComparisonRequest:
    account_id: str
    date_from: str
    date_to: str
    opening_snapshot_date: str
    universe_snapshot_id: str
    rules: Rules
    cost_model: CostModel
    sample_label: str
    trading_dates: tuple[str, ...]


@dataclass(frozen=True)
class ComparisonResult:
    run_id: str
    input_sha256: str
    status: str
    track_status: Mapping[str, str]
    reason_codes: tuple[str, ...]


@dataclass
class _Track:
    state: PortfolioState
    complete: bool = True
    missing: set[str] = field(default_factory=set)
    unknown_cost_symbols: set[str] = field(default_factory=set)
    peak: Decimal | None = None
    external_flow: Decimal = ZERO
    sequence: int = 0


@dataclass(frozen=True)
class _Event:
    track: str
    sequence_no: int
    source_type: str
    source_id: str | None
    intent_source: str
    decision_date: str | None
    execution_date: str | None
    symbol: str | None
    action: str
    requested_quantity: Decimal | None
    filled_quantity: Decimal | None
    requested_weight: Decimal | None
    fill_price: Decimal | None
    gross_amount: Decimal | None
    commission: Decimal | None
    stamp_duty: Decimal | None
    fees: Decimal | None
    slippage: Decimal | None
    execution_status: str
    reason_codes: tuple[str, ...]
    detail: Mapping[str, object]


@dataclass(frozen=True)
class _Daily:
    track: str
    trade_date: str
    state: PortfolioState
    market_value: Decimal | None
    net_asset: Decimal | None
    drawdown: Decimal | None
    external_flow: Decimal
    complete: bool
    missing: tuple[str, ...]
    prices: Mapping[str, Decimal | None]
    unknown_cost_symbols: frozenset[str] = frozenset()


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _canonical_hash(payload: object) -> str:
    return hashlib.sha256(json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _decimal(value: object | None) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _validate_trading_dates(request: ComparisonRequest) -> tuple[str, ...]:
    dates = request.trading_dates
    if not dates:
        raise ValueError("trading_dates must be nonempty")
    try:
        parsed = tuple(date.fromisoformat(value) for value in dates)
    except (TypeError, ValueError):
        raise ValueError("trading_dates must contain ISO dates") from None
    if tuple(sorted(parsed)) != parsed or len(set(parsed)) != len(parsed):
        raise ValueError("trading_dates must be sorted and unique")
    if any(value < date.fromisoformat(request.date_from) or value > date.fromisoformat(request.date_to) for value in parsed):
        raise ValueError("trading_dates must be within the requested range")
    return dates


def _validate_attribution_tolerance(request: ComparisonRequest) -> Decimal:
    value = request.cost_model.attribution_tolerance_cny
    if isinstance(value, bool):
        raise ValueError("attribution_tolerance_cny must be a finite nonnegative decimal")
    try:
        parsed = Decimal(str(value))
    except Exception:
        raise ValueError("attribution_tolerance_cny must be a finite nonnegative decimal") from None
    if not parsed.is_finite() or parsed < ZERO:
        raise ValueError("attribution_tolerance_cny must be a finite nonnegative decimal")
    return parsed


def _database_lock_path(conn: sqlite3.Connection) -> Path:
    row = conn.execute("PRAGMA database_list").fetchone()
    database = "" if row is None else row[2]
    if database:
        return Path(database).with_name(Path(database).name + ".comparison.lock")
    return Path.cwd() / ".investment-ledger-comparison.lock"


def _new_state(state: PortfolioState, *, cash: Decimal | None = None, debt: Decimal | None = None, positions: Mapping[str, Position] | None = None, as_of_date: str | None = None) -> PortfolioState:
    return PortfolioState(
        cash=state.cash if cash is None else cash,
        debt=state.debt if debt is None else debt,
        positions=MappingProxyType(dict(state.positions if positions is None else positions)),
        as_of_date=state.as_of_date if as_of_date is None else as_of_date,
    )


def _opening_state(conn: sqlite3.Connection, request: ComparisonRequest) -> tuple[PortfolioState | None, bool, dict[str, object], tuple[str, ...]]:
    snapshot = conn.execute(
        "SELECT * FROM account_snapshots WHERE account_id = ? AND as_of_date = ?",
        (request.account_id, request.opening_snapshot_date),
    ).fetchone()
    positions = conn.execute(
        "SELECT * FROM account_snapshot_positions WHERE account_id = ? AND as_of_date = ? ORDER BY symbol",
        (request.account_id, request.opening_snapshot_date),
    ).fetchall()
    payload = {"snapshot": None if snapshot is None else dict(snapshot), "positions": [dict(row) for row in positions]}
    if snapshot is None:
        return None, False, payload, ("opening_snapshot_missing",)
    required = ("cash", "debt", "net_asset")
    if snapshot["verification_status"] != "verified" or any(snapshot[item] is None for item in required):
        return None, False, payload, ("holdings_only_opening",)
    state_positions: dict[str, Position] = {}
    missing: list[str] = []
    for row in positions:
        if row["verification_status"] != "verified":
            missing.append(f"opening_position_unverified:{row['symbol']}")
            continue
        quantity = Decimal(row["quantity"])
        if quantity <= ZERO:
            continue
        average_cost = _decimal(row["average_cost"])
        if average_cost is None:
            # PortfolioState needs a numeric carrying value, but marking never uses it.
            average_cost = ZERO
            missing.append(f"opening_cost_unknown:{row['symbol']}")
        state_positions[row["symbol"]] = Position(
            symbol=row["symbol"], name=row["name"], quantity=quantity,
            average_cost=average_cost,
            lots=(Lot("", quantity),),
        )
    state = PortfolioState(
        cash=Decimal(snapshot["cash"]), debt=Decimal(snapshot["debt"]),
        positions=MappingProxyType(state_positions), as_of_date=request.opening_snapshot_date,
    )
    return state, not missing, payload, tuple(missing)


def _rows(conn: sqlite3.Connection, sql: str, params: Sequence[object] = ()) -> list[dict[str, object]]:
    return [dict(row) for row in conn.execute(sql, params)]


def _active_batches(conn: sqlite3.Connection, request: ComparisonRequest, track: str) -> list[dict[str, object]]:
    placeholders = ",".join("?" for _ in request.trading_dates)
    return _rows(conn, "SELECT batch.* FROM decision_active_slots AS slot "
        "JOIN decision_batches AS batch ON batch.batch_id = slot.batch_id "
        f"WHERE slot.track = ? AND batch.status = 'ready' AND batch.universe_snapshot_id = ? "
        "AND batch.next_session_date <= ? "
        f"AND (batch.next_session_date IN ({placeholders}) OR EXISTS (SELECT 1 FROM decision_orders AS overlap WHERE overlap.batch_id = batch.batch_id AND overlap.valid_until >= ? AND overlap.valid_from <= ?)) "
        "ORDER BY batch.as_of_date, batch.batch_id",
        (track, request.universe_snapshot_id, request.date_to, *request.trading_dates, request.date_from, request.date_to))


def _orders_for_batches(conn: sqlite3.Connection, batches: Sequence[Mapping[str, object]], request: ComparisonRequest) -> list[dict[str, object]]:
    if not batches:
        return []
    ids = [str(batch["batch_id"]) for batch in batches]
    rows = _rows(conn, "SELECT batch.batch_id, batch.as_of_date, batch.cutoff_ts, batch.execution_cutoff_ts, "
        "batch.next_session_date, batch.intent_source, batch.verification_status AS batch_verification_status, order_row.* "
        "FROM decision_batches AS batch JOIN decision_orders AS order_row ON order_row.batch_id = batch.batch_id "
        f"WHERE batch.batch_id IN ({','.join('?' for _ in ids)}) AND order_row.valid_until >= ? AND order_row.valid_from <= ? "
        "ORDER BY batch.as_of_date, batch.batch_id, order_row.sequence_no, order_row.decision_id", (*ids, request.date_from, request.date_to))
    return rows


def _reachable_symbols(
    conn: sqlite3.Connection,
    request: ComparisonRequest,
    opening: Mapping[str, object],
    actual_orders: Sequence[Mapping[str, object]],
    filtered_orders: Sequence[Mapping[str, object]],
    shadow_orders: Sequence[Mapping[str, object]],
) -> frozenset[str]:
    sources: list[Mapping[str, object]] = []
    opening_positions = opening.get("positions")
    if isinstance(opening_positions, list):
        sources.extend(opening_positions)
    sources.extend(_rows(
        conn,
        "SELECT symbol FROM account_snapshot_positions WHERE account_id = ? AND as_of_date = ?",
        (request.account_id, request.date_to),
    ))
    sources.extend(_rows(
        conn, "SELECT symbol FROM universe_members WHERE snapshot_id = ?", (request.universe_snapshot_id,)
    ))
    sources.extend(_rows(
        conn,
        "SELECT symbol FROM trades WHERE account_id = ? AND trade_date BETWEEN ? AND ?",
        (request.account_id, request.date_from, request.date_to),
    ))
    sources.extend(_rows(
        conn,
        "SELECT symbol FROM corporate_actions WHERE account_id = ? AND action_date BETWEEN ? AND ?",
        (request.account_id, request.date_from, request.date_to),
    ))
    sources.extend(actual_orders)
    sources.extend(filtered_orders)
    sources.extend(shadow_orders)
    return frozenset(str(row["symbol"]) for row in sources if row.get("symbol") is not None)


def _manifest_order(row: Mapping[str, object]) -> dict[str, object]:
    fields = (
        "decision_id", "batch_id", "track", "sequence_no", "symbol", "action",
        "trade_type", "permission", "target_weight", "max_weight", "risk_budget_r",
        "stress_stop_price", "max_open_gap_pct", "valid_from", "valid_until",
        "verification_status", "reason_codes_json",
        "evidence_snapshot_ids_json",
    )
    result = {field: row.get(field) for field in fields}
    result["logic_invalidation_present"] = bool(row.get("logic_invalidation"))
    result["reason_codes"] = [
        _project_reason_code(value)
        for value in json.loads(str(result.pop("reason_codes_json")))
        if isinstance(value, str)
    ]
    result["evidence_snapshot_ids"] = json.loads(
        str(result.pop("evidence_snapshot_ids_json"))
    )
    return result


_SCORING_EVIDENCE_STATUSES = frozenset((
    "allowed", "blocked", "breach", "complete", "compliant", "fail", "failed",
    "green", "no", "noncompliant", "ok", "pass", "passed", "red", "unverified",
    "verified", "violated", "within_limit", "yes",
))
_SCORING_SUBCHECKS = frozenset((
    "account_gate", "action_allowed", "cash_buffer", "cash_gate", "debt_direction",
    "debt_gate", "drawdown_state", "execution_match", "execution_status",
    "external_flow_separation", "fomo", "financing_classification", "frozen_cutoff",
    "frozen_plan", "industry", "industry_chain", "legal_risk_reduction",
    "logic_gate", "logic_invalidation", "market_constraints", "market_gate",
    "max_open_gap", "max_weight", "permission_match", "per_trade_r",
    "portfolio_stress", "pretrade_provenance", "profit_driver", "quantity_feasibility",
    "recorded_costs", "recovery_anchor", "repayment_priority", "retrospective_thesis",
    "revenge", "risk_budget", "risk_reduction", "sector_gate", "sell_strong_buy_weak",
    "single_stock", "stock_gate", "stock_to_nav", "stress_stop", "target_weight",
    "timing_constraints", "total_open_risk", "validity_window", "verified_plan",
))
_SCORING_COMPONENTS = frozenset((
    "account_permission", "behavioral_discipline", "cash_and_leverage",
    "concentration", "debt_and_cash_flow", "drawdown_response",
    "exit_and_risk_plan", "feasibility_and_costs", "four_gates_and_logic",
    "plan_adherence", "portfolio_limits", "stress_and_open_risk",
    "timing_protocol",
))
_SCORING_SIGNAL_TYPES = frozenset((
    "account_gate", "account_permission", "behavioral_discipline",
    "cash_and_leverage", "classification_gate", "concentration",
    "concentration_gate", "data_freshness", "debt_and_cash_flow",
    "drawdown_response", "exit_and_risk_plan", "feasibility_and_costs",
    "four_gates_and_logic", "leverage_gate", "logic_gate", "market_gate",
    "plan_adherence", "portfolio_limits", "risk_plan", "sector_gate",
    "stock_gate", "stress_and_open_risk", "stress_gate", "timing_protocol",
    "valuation_gate",
)) | frozenset(
    f"{component}:{subcheck}"
    for component in _SCORING_COMPONENTS
    for subcheck in _SCORING_SUBCHECKS
)
_SCORING_REASON_CODES = frozenset((
    "account_gate_not_green", "account_green", "account_red",
    "account_red_buy", "account_red_financing", "board_lot_violation",
    "cash_flow_unverified", "cash_red", "classification_gate_not_passing",
    "classification_unverified", "crowding_red", "debt_priority_violation",
    "drawdown_response_red", "drawdown_violation", "external_flow_misclassified",
    "fee_unverified", "fomo", "industry_chain_limit", "industry_limit",
    "late_packet", "leverage_red", "logic_unverified", "market_gate_not_passing",
    "market_red", "missing_gate", "missing_logic", "missing_logic_invalidation",
    "missing_max_open_gap", "missing_max_open_gap_pct", "missing_max_weight",
    "missing_risk_budget", "missing_risk_budget_r", "missing_stress_stop",
    "missing_stress_stop_price", "missing_target_weight", "negative_cash",
    "no_pretrade_plan", "open_risk_red", "order_expired", "permission_blocked",
    "plan_deviation", "position_limit", "profit_driver_absolute_limit",
    "profit_driver_limit", "recovery_anchor",
    "retrospective_thesis", "revenge", "same_day_rotation",
    "sector_gate_not_passing", "sell_strong_buy_weak", "single_stock_limit",
    "slippage_unverified", "stock_gate_not_passing", "stock_to_nav_red",
    "stress_red", "t1_violation", "timing_violation", "trade_risk_limit",
    "type_limit", "unauthorized_action", "valuation_unverified",
    "within_industry_chain_limit", "within_industry_limit",
    "within_position_limit", "within_profit_driver_limit",
))


def _privacy_hash(value: object) -> str:
    return "sha256:" + hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def _project_signal_type(value: object) -> str:
    signal = str(value)
    return signal if signal in _SCORING_SIGNAL_TYPES else _privacy_hash(signal)


def _project_reason_code(value: object) -> str:
    reason = str(value)
    return reason if reason in _SCORING_REASON_CODES else _privacy_hash(reason)


def _scoring_evidence_payload(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, object] = {}
    status = value.get("status")
    if isinstance(status, str) and status.casefold() in _SCORING_EVIDENCE_STATUSES:
        result["status"] = status.casefold()
    subchecks = value.get("subchecks")
    if isinstance(subchecks, dict):
        projected: dict[str, str] = {}
        for name, child in subchecks.items():
            if (
                isinstance(name, str)
                and name in _SCORING_SUBCHECKS
                and isinstance(child, str)
                and child.casefold() in _SCORING_EVIDENCE_STATUSES
            ):
                projected[name] = child.casefold()
        if projected:
            result["subchecks"] = projected
    return result


def _manifest_evidence(
    conn: sqlite3.Connection,
    orders: Sequence[Mapping[str, object]],
) -> list[dict[str, object]]:
    identifiers = sorted({
        identifier
        for row in orders
        for identifier in json.loads(str(row["evidence_snapshot_ids_json"]))
    })
    if not identifiers:
        return []
    rows = _rows(conn, "SELECT snapshot_id, as_of_date, available_at, signal_type, "
        "payload_json, verification_status, source FROM decision_snapshots "
        "WHERE snapshot_id IN ({}) ORDER BY snapshot_id".format(
            ",".join("?" for _ in identifiers)
        ), identifiers)
    projected: list[dict[str, object]] = []
    for row in rows:
        try:
            payload = json.loads(str(row["payload_json"]))
        except json.JSONDecodeError:
            payload = None
        projected.append({
            "snapshot_id": row["snapshot_id"],
            "as_of_date": row["as_of_date"],
            "available_at": row["available_at"],
            "signal_type": _project_signal_type(row["signal_type"]),
            "verification_status": row["verification_status"],
            "scoring": _scoring_evidence_payload(payload),
            "payload_sha256": hashlib.sha256(
                str(row["payload_json"]).encode("utf-8")
            ).hexdigest(),
            "source_sha256": hashlib.sha256(
                str(row["source"]).encode("utf-8")
            ).hexdigest(),
        })
    return projected


def _manifest_batch(
    conn: sqlite3.Connection,
    batch: Mapping[str, object] | None,
    orders: Sequence[Mapping[str, object]],
    day: str,
) -> dict[str, object] | None:
    if batch is None:
        return None
    batch_id = str(batch["batch_id"])
    selected_orders = [
        row for row in orders
        if str(row["batch_id"]) == batch_id
        and str(row["valid_from"]) <= day <= str(row["valid_until"])
    ]
    return {
        "batch_id": batch_id,
        "as_of_date": batch["as_of_date"],
        "cutoff_ts": batch["cutoff_ts"],
        "execution_cutoff_ts": batch["execution_cutoff_ts"],
        "next_session_date": batch["next_session_date"],
        "intent_source": batch["intent_source"],
        "verification_status": batch["verification_status"],
        "status": batch["status"],
        "orders": [_manifest_order(row) for row in selected_orders],
        "evidence": _manifest_evidence(conn, selected_orders),
    }


def _manifest_price_bars(
    conn: sqlite3.Connection,
    request: ComparisonRequest,
    symbols: frozenset[str],
    price_adjustments: Mapping[str, str],
) -> dict[str, dict[str, dict[str, object]]]:
    result: dict[str, dict[str, dict[str, object]]] = {}
    for day in request.trading_dates:
        by_symbol: dict[str, dict[str, object]] = {}
        for symbol in sorted(symbols):
            adjustment = price_adjustments[symbol]
            row = conn.execute(
                "SELECT * FROM market_prices WHERE symbol = ? AND trade_date = ? "
                "AND adjustment = ? LIMIT 1",
                (symbol, day, adjustment),
            ).fetchone()
            previous = conn.execute(
                "SELECT trade_date, close FROM market_prices WHERE symbol = ? AND trade_date < ? "
                "AND adjustment = ? ORDER BY trade_date DESC LIMIT 1",
                (symbol, day, adjustment),
            ).fetchone()
            by_symbol[symbol] = {
                "symbol": symbol,
                "trade_date": day,
                "adjustment": adjustment,
                "open": None if row is None else row["open"],
                "high": None if row is None else row["high"],
                "low": None if row is None else row["low"],
                "close": None if row is None else row["close"],
                "volume": None if row is None else row["volume"],
                "previous_trade_date": None if previous is None else previous["trade_date"],
                "previous_close": None if previous is None else previous["close"],
            }
        result[day] = by_symbol
    return result


def _scoring_manifest(
    conn: sqlite3.Connection,
    request: ComparisonRequest,
    batches: Mapping[str, Sequence[Mapping[str, object]]],
    orders: Mapping[str, Sequence[Mapping[str, object]]],
    reachable_symbols: frozenset[str],
    price_adjustments: Mapping[str, str],
) -> dict[str, object]:
    plans: dict[str, dict[str, object]] = {}
    for day in request.trading_dates:
        plans[day] = {}
        for track in ("actual", "filtered", "shadow"):
            selected = _choose_batch(
                batches[track], orders[track], day,
                prefer_pretrade=track in {"actual", "filtered"},
            )
            plans[day][track] = _manifest_batch(conn, selected, orders[track], day)
    benchmark_symbols = [
        str(row["symbol"])
        for row in conn.execute(
            "SELECT symbol FROM universe_members WHERE snapshot_id = ? AND eligible = 1 "
            "ORDER BY symbol",
            (request.universe_snapshot_id,),
        )
    ]
    week_row = conn.execute(
        "SELECT week_start FROM universe_snapshots WHERE snapshot_id = ?",
        (request.universe_snapshot_id,),
    ).fetchone()
    return {
        "manifest_version": 2,
        "week_start": request.date_from if week_row is None else week_row["week_start"],
        "trading_dates": list(request.trading_dates),
        "attribution_tolerance_cny": str(request.cost_model.attribution_tolerance_cny),
        "benchmark_symbols": benchmark_symbols,
        "plans": plans,
        "price_adjustments": dict(price_adjustments),
        "price_bars": _manifest_price_bars(
            conn, request, reachable_symbols, price_adjustments
        ),
    }


def _price_adjustments(
    conn: sqlite3.Connection,
    request: ComparisonRequest,
    symbols: frozenset[str],
    raw_required_symbols: frozenset[str],
) -> Mapping[str, str]:
    selected: dict[str, str] = {}
    for symbol in sorted(symbols):
        if symbol in raw_required_symbols:
            selected[symbol] = "raw"
            continue
        rows = conn.execute(
            "SELECT DISTINCT adjustment FROM market_prices WHERE symbol = ? AND trade_date <= ? ORDER BY adjustment",
            (symbol, request.date_to),
        ).fetchall()
        available = tuple(str(row["adjustment"]) for row in rows)
        if "qfq" in available:
            selected[symbol] = "qfq"
        elif "raw" in available:
            selected[symbol] = "raw"
        elif available:
            selected[symbol] = available[0]
        else:
            selected[symbol] = "unknown"
    return MappingProxyType(selected)


def _input_hash(
    conn: sqlite3.Connection,
    request: ComparisonRequest,
    opening: dict[str, object],
    actual_batches: list[dict[str, object]],
    filtered_batches: list[dict[str, object]],
    shadow_batches: list[dict[str, object]],
    actual_orders: list[dict[str, object]],
    filtered_orders: list[dict[str, object]],
    shadow_orders: list[dict[str, object]],
    raw_required_symbols: frozenset[str],
    reachable_symbols: frozenset[str],
    price_adjustments: Mapping[str, str],
    scoring_manifest: Mapping[str, object],
) -> str:
    evidence_ids = sorted({identifier for row in actual_orders + filtered_orders + shadow_orders for identifier in json.loads(str(row["evidence_snapshot_ids_json"]))})
    evidence = [] if not evidence_ids else _rows(conn, "SELECT * FROM decision_snapshots WHERE snapshot_id IN ({}) ORDER BY snapshot_id".format(",".join("?" for _ in evidence_ids)), evidence_ids)
    closing_positions = _rows(conn, "SELECT * FROM account_snapshot_positions WHERE account_id = ? AND as_of_date = ? ORDER BY symbol", (request.account_id, request.date_to))
    universe_members = _rows(conn, "SELECT * FROM universe_members WHERE snapshot_id = ? ORDER BY symbol", (request.universe_snapshot_id,))
    trades = _rows(conn, "SELECT * FROM trades WHERE account_id = ? AND trade_date BETWEEN ? AND ? ORDER BY traded_at, source_row, trade_id", (request.account_id, request.date_from, request.date_to))
    actions = _rows(conn, "SELECT * FROM corporate_actions WHERE account_id = ? AND action_date BETWEEN ? AND ? ORDER BY action_date, action_id", (request.account_id, request.date_from, request.date_to))
    price_rows: list[dict[str, object]] = []
    class_rows: list[dict[str, object]] = []
    for symbol in sorted(reachable_symbols):
        price_rows.extend(_rows(
            conn,
            "SELECT * FROM market_prices WHERE symbol = ? AND adjustment = ? AND trade_date <= ? ORDER BY trade_date",
            (symbol, price_adjustments[symbol], request.date_to),
        ))
        class_rows.extend(_rows(conn, "SELECT * FROM instrument_classifications WHERE symbol = ? AND valid_from <= ? AND (valid_to IS NULL OR valid_to >= ?) ORDER BY valid_from, classification_id", (symbol, request.date_to, request.date_from)))
    payload = {
        "request": {
            "account_id": request.account_id, "date_from": request.date_from, "date_to": request.date_to,
            "opening_snapshot_date": request.opening_snapshot_date, "universe_snapshot_id": request.universe_snapshot_id,
            "sample_label": request.sample_label, "rules": request.rules.to_dict(),
            "trading_dates": request.trading_dates,
            "cost_model": {key: None if value is None else str(value) for key, value in request.cost_model.__dict__.items()},
        },
        "opening": opening,
        "closing": _rows(conn, "SELECT * FROM account_snapshots WHERE account_id = ? AND as_of_date = ?", (request.account_id, request.date_to)),
        "closing_positions": closing_positions,
        "universe": _rows(conn, "SELECT * FROM universe_snapshots WHERE snapshot_id = ?", (request.universe_snapshot_id,)),
        "universe_members": universe_members,
        "trades": trades,
        "cash_events": _rows(conn, "SELECT * FROM cash_events WHERE account_id = ? AND substr(event_at, 1, 10) BETWEEN ? AND ? ORDER BY event_at, event_id", (request.account_id, request.date_from, request.date_to)),
        "corporate_actions": actions,
        "raw_required_symbols": sorted(raw_required_symbols),
        "relevant_symbols": sorted(reachable_symbols),
        "price_adjustments": dict(price_adjustments),
        "prices": price_rows,
        "classifications": class_rows,
        "actual_batches": actual_batches, "filtered_batches": filtered_batches,
        "shadow_batches": shadow_batches, "actual_orders": actual_orders,
        "filtered_orders": filtered_orders, "shadow_orders": shadow_orders,
        "decision_evidence": evidence, "scoring_manifest": scoring_manifest,
    }
    return _canonical_hash(payload)


def _trade_days(conn: sqlite3.Connection, request: ComparisonRequest) -> list[str]:
    del conn
    return list(request.trading_dates)


def _raw_required_symbols(conn: sqlite3.Connection, request: ComparisonRequest) -> frozenset[str]:
    rows = conn.execute(
        "SELECT symbol FROM corporate_actions WHERE account_id = ? AND action_date BETWEEN ? AND ? "
        "AND verification_status = 'verified' AND ((action_type = 'cash_dividend' AND cash_per_share IS NOT NULL) "
        "OR (action_type = 'share_change' AND share_ratio IS NOT NULL))",
        (request.account_id, request.date_from, request.date_to),
    ).fetchall()
    return frozenset(str(row["symbol"]) for row in rows)


def _missing_required_raw_symbols(
    conn: sqlite3.Connection,
    request: ComparisonRequest,
    raw_required_symbols: frozenset[str],
) -> frozenset[str]:
    return frozenset(
        symbol for symbol in raw_required_symbols
        if conn.execute(
            "SELECT 1 FROM market_prices WHERE symbol = ? AND adjustment = 'raw' "
            "AND trade_date <= ? LIMIT 1",
            (symbol, request.date_to),
        ).fetchone() is None
    )


def _exact_price_row(
    conn: sqlite3.Connection,
    symbol: str,
    day: str,
    price_adjustments: Mapping[str, str],
) -> sqlite3.Row | None:
    adjustment = price_adjustments.get(symbol)
    if adjustment is None:
        return None
    return conn.execute(
        "SELECT * FROM market_prices WHERE symbol = ? AND trade_date = ? AND adjustment = ? LIMIT 1",
        (symbol, day, adjustment),
    ).fetchone()


def _price_bar(conn: sqlite3.Connection, symbol: str, day: str, price_adjustments: Mapping[str, str]) -> PriceBar | None:
    row = _exact_price_row(conn, symbol, day, price_adjustments)
    if row is None or row["open"] is None or row["high"] is None or row["low"] is None or row["close"] is None:
        return None
    previous = conn.execute(
        "SELECT close FROM market_prices WHERE symbol = ? AND trade_date < ? AND adjustment = ? "
        "ORDER BY trade_date DESC LIMIT 1",
        (symbol, day, price_adjustments[symbol]),
    ).fetchone()
    return PriceBar(symbol=symbol, trade_date=day, open=Decimal(row["open"]), high=Decimal(row["high"]), low=Decimal(row["low"]), close=Decimal(row["close"]), previous_close=None if previous is None else Decimal(previous["close"]), volume=_decimal(row["volume"]))


def _decision(row: Mapping[str, object]) -> DecisionOrder:
    value = lambda name: _decimal(row[name])
    return DecisionOrder(
        decision_id=str(row["decision_id"]), batch_id=str(row["batch_id"]), track=str(row["track"]), sequence_no=int(row["sequence_no"]),
        symbol=str(row["symbol"]), action=str(row["action"]), trade_type=str(row["trade_type"]), permission=str(row["permission"]),
        target_weight=value("target_weight"), max_weight=value("max_weight"), risk_budget_r=value("risk_budget_r"), stress_stop_price=value("stress_stop_price"), max_open_gap_pct=value("max_open_gap_pct"),
        logic_invalidation=None if row["logic_invalidation"] is None else str(row["logic_invalidation"]), valid_from=str(row["valid_from"]), valid_until=str(row["valid_until"]),
        reason_codes=tuple(json.loads(str(row["reason_codes_json"]))), evidence_snapshot_ids=tuple(json.loads(str(row["evidence_snapshot_ids_json"]))), verification_status=str(row["verification_status"]),
    )


def _order_is_on_time(conn: sqlite3.Connection, row: Mapping[str, object]) -> tuple[bool, tuple[str, ...]]:
    if row["batch_verification_status"] != "verified" or row["verification_status"] != "verified":
        return False, ("decision_unverified",)
    evidence_ids = json.loads(str(row["evidence_snapshot_ids_json"]))
    if not evidence_ids:
        return True, ()
    rows = _rows(conn, "SELECT snapshot_id, as_of_date, available_at, verification_status FROM decision_snapshots WHERE snapshot_id IN ({})".format(",".join("?" for _ in evidence_ids)), evidence_ids)
    if len(rows) != len(evidence_ids):
        return False, ("decision_evidence_missing",)
    def instant(value: object) -> datetime:
        parsed = datetime.fromisoformat(str(value))
        if parsed.tzinfo is None:
            raise ValueError("decision timestamp must be timezone-aware")
        return parsed.astimezone(timezone.utc)
    if any(item["verification_status"] != "verified" or item["available_at"] is None or instant(item["available_at"]) > instant(row["cutoff_ts"]) or str(item["as_of_date"]) > str(row["as_of_date"]) for item in rows):
        return False, ("decision_evidence_not_on_time",)
    return True, ()


def _append(events: list[_Event], runtime: _Track, **kwargs: object) -> None:
    runtime.sequence += 1
    events.append(_Event(sequence_no=runtime.sequence, **kwargs))


def _mark_incomplete(track: _Track, reason: str) -> None:
    track.complete = False
    track.missing.add(reason)


def _apply_cash_and_actions(tracks: Mapping[str, _Track], day: str, events: list[_Event], cash_rows: Sequence[Mapping[str, object]], action_rows: Sequence[Mapping[str, object]]) -> None:
    for row in cash_rows:
        amount = Decimal(row["amount"])
        if row["event_type"] in {"external_deposit", "external_withdrawal"}:
            for name, track in tracks.items():
                track.state = _new_state(track.state, cash=track.state.cash + amount, as_of_date=day)
                track.external_flow += amount
                _append(events, track, track=name, source_type="cash_event", source_id=row["event_id"], intent_source="broker_statement", decision_date=None, execution_date=day, symbol=None, action=row["event_type"], requested_quantity=None, filled_quantity=None, requested_weight=None, fill_price=None, gross_amount=amount, commission=ZERO, stamp_duty=ZERO, fees=ZERO, slippage=ZERO, execution_status="filled", reason_codes=(row["event_type"],), detail={})
        elif row["event_type"] == "financing_interest":
            track = tracks["actual"]
            track.state = _new_state(track.state, cash=track.state.cash + amount, as_of_date=day)
            _append(events, track, track="actual", source_type="cash_event", source_id=row["event_id"], intent_source="broker_statement", decision_date=None, execution_date=day, symbol=None, action="financing_interest", requested_quantity=None, filled_quantity=None, requested_weight=None, fill_price=None, gross_amount=amount, commission=ZERO, stamp_duty=ZERO, fees=ZERO, slippage=ZERO, execution_status="filled", reason_codes=("financing_interest",), detail={})
    for row in action_rows:
        verified = row["verification_status"] == "verified"
        if row["action_type"] == "cash_dividend" and verified and row["cash_per_share"] is not None:
            per_share = Decimal(row["cash_per_share"])
            for name, track in tracks.items():
                position = track.state.positions.get(row["symbol"])
                amount = ZERO if position is None else position.quantity * per_share
                track.state = _new_state(track.state, cash=track.state.cash + amount, as_of_date=day)
                _append(events, track, track=name, source_type="corporate_action", source_id=row["action_id"], intent_source="corporate_action", decision_date=None, execution_date=day, symbol=row["symbol"], action="cash_dividend", requested_quantity=None, filled_quantity=None, requested_weight=None, fill_price=per_share, gross_amount=amount, commission=ZERO, stamp_duty=ZERO, fees=ZERO, slippage=ZERO, execution_status="filled", reason_codes=("cash_per_share",), detail={})
        elif row["action_type"] == "share_change" and verified and row["share_ratio"] is not None:
            factor = Decimal("1") + Decimal(row["share_ratio"])
            if factor <= ZERO:
                for track in tracks.values():
                    _mark_incomplete(track, f"invalid_share_ratio:{row['symbol']}")
                continue
            for name, track in tracks.items():
                position = track.state.positions.get(row["symbol"])
                if position is not None:
                    positions = dict(track.state.positions)
                    positions[row["symbol"]] = Position(position.symbol, position.name, position.quantity * factor, position.average_cost / factor, tuple(Lot(lot.acquired_date, lot.quantity * factor) for lot in position.lots))
                    track.state = _new_state(track.state, positions=positions, as_of_date=day)
                _append(events, track, track=name, source_type="corporate_action", source_id=row["action_id"], intent_source="corporate_action", decision_date=None, execution_date=day, symbol=row["symbol"], action="share_change", requested_quantity=None, filled_quantity=None, requested_weight=None, fill_price=None, gross_amount=None, commission=ZERO, stamp_duty=ZERO, fees=ZERO, slippage=ZERO, execution_status="filled", reason_codes=("share_ratio",), detail={})
        elif row["action_type"] == "share_change" and verified and row["quantity_delta"] is not None:
            actual = tracks["actual"]
            position = actual.state.positions.get(row["symbol"])
            if position is None or position.quantity + Decimal(row["quantity_delta"]) < ZERO:
                _mark_incomplete(actual, f"invalid_account_quantity_change:{row['symbol']}")
            else:
                positions = dict(actual.state.positions)
                quantity = position.quantity + Decimal(row["quantity_delta"])
                if quantity == ZERO:
                    positions.pop(row["symbol"])
                else:
                    positions[row["symbol"]] = Position(position.symbol, position.name, quantity, position.average_cost, position.lots + (Lot(day, Decimal(row["quantity_delta"])),))
                actual.state = _new_state(actual.state, positions=positions, as_of_date=day)
                _append(events, actual, track="actual", source_type="corporate_action", source_id=row["action_id"], intent_source="corporate_action", decision_date=None, execution_date=day, symbol=row["symbol"], action="share_change", requested_quantity=Decimal(row["quantity_delta"]), filled_quantity=Decimal(row["quantity_delta"]), requested_weight=None, fill_price=None, gross_amount=None, commission=ZERO, stamp_duty=ZERO, fees=ZERO, slippage=ZERO, execution_status="filled", reason_codes=("account_quantity_delta",), detail={})
            for name, track in tracks.items():
                if name == "actual":
                    continue
                _mark_incomplete(track, f"account_total_corporate_action:{row['action_id']}")
                _append(events, track, track=name, source_type="corporate_action", source_id=row["action_id"], intent_source="corporate_action", decision_date=None, execution_date=day, symbol=row["symbol"], action="share_change", requested_quantity=None, filled_quantity=None, requested_weight=None, fill_price=None, gross_amount=None, commission=None, stamp_duty=None, fees=None, slippage=None, execution_status="unavailable", reason_codes=("counterfactual_action_terms_unavailable",), detail={})
        else:
            if row["cash_amount"] is not None:
                actual = tracks["actual"]
                amount = Decimal(row["cash_amount"])
                actual.state = _new_state(actual.state, cash=actual.state.cash + amount, as_of_date=day)
                _append(events, actual, track="actual", source_type="corporate_action", source_id=row["action_id"], intent_source="corporate_action", decision_date=None, execution_date=day, symbol=row["symbol"], action=row["action_type"], requested_quantity=None, filled_quantity=None, requested_weight=None, fill_price=None, gross_amount=amount, commission=ZERO, stamp_duty=ZERO, fees=ZERO, slippage=ZERO, execution_status="filled", reason_codes=("account_total_action",), detail={})
            for name, track in tracks.items():
                if name == "actual" and verified:
                    continue
                _mark_incomplete(track, ("unverified_corporate_action" if not verified else "account_total_corporate_action") + f":{row['action_id']}")
                if name != "actual":
                    _append(events, track, track=name, source_type="corporate_action", source_id=row["action_id"], intent_source="corporate_action", decision_date=None, execution_date=day, symbol=row["symbol"], action=row["action_type"], requested_quantity=None, filled_quantity=None, requested_weight=None, fill_price=None, gross_amount=None, commission=None, stamp_duty=None, fees=None, slippage=None, execution_status="unavailable", reason_codes=("counterfactual_action_terms_unavailable",), detail={})


def _schedule_rows(conn: sqlite3.Connection, request: ComparisonRequest, table: str) -> tuple[dict[str, list[dict[str, object]]], tuple[str, ...]]:
    if table == "cash_events":
        rows = _rows(conn, "SELECT * FROM cash_events WHERE account_id = ? AND substr(event_at, 1, 10) BETWEEN ? AND ? ORDER BY event_at, event_id", (request.account_id, request.date_from, request.date_to))
        row_date = lambda row: str(row["event_at"])[:10]
        identity = lambda row: str(row["event_id"])
    else:
        rows = _rows(conn, "SELECT * FROM corporate_actions WHERE account_id = ? AND action_date BETWEEN ? AND ? ORDER BY action_date, action_id", (request.account_id, request.date_from, request.date_to))
        row_date = lambda row: str(row["action_date"])
        identity = lambda row: str(row["action_id"])
    schedule = {day: [] for day in request.trading_dates}
    unavailable: list[str] = []
    for row in rows:
        target = next((day for day in request.trading_dates if day >= row_date(row)), None)
        if target is None:
            unavailable.append(f"off_session_{table}_unavailable:{identity(row)}")
        else:
            schedule[target].append(row)
    return schedule, tuple(unavailable)


def _apply_counterfactual_interest(tracks: Mapping[str, _Track], day: str, cost_model: CostModel, events: list[_Event]) -> None:
    for name in ("filtered", "hold"):
        track = tracks[name]
        if track.state.debt <= ZERO:
            continue
        if cost_model.financing_daily_rate is None:
            _mark_incomplete(track, "financing_rate_unfrozen")
            continue
        amount = track.state.debt * cost_model.financing_daily_rate
        track.state = _new_state(track.state, cash=track.state.cash - amount, as_of_date=day)
        _append(events, track, track=name, source_type="financing_interest", source_id=None, intent_source="comparison_config", decision_date=None, execution_date=day, symbol=None, action="financing_interest", requested_quantity=None, filled_quantity=None, requested_weight=None, fill_price=None, gross_amount=-amount, commission=ZERO, stamp_duty=ZERO, fees=ZERO, slippage=ZERO, execution_status="filled", reason_codes=("financing_daily_rate",), detail={})


def _status(value: str) -> str:
    return {"executed": "filled", "partial": "partial"}.get(value, "blocked")


def _realized_sell_detail(
    state: PortfolioState,
    symbol: str,
    quantity: Decimal,
    trade_date: str,
    net_proceeds: Decimal,
    *,
    cost_basis_known: bool,
) -> dict[str, object]:
    position = state.positions.get(symbol)
    if position is None or quantity <= ZERO:
        return {}
    executed = min(quantity, position.quantity)
    remaining = executed
    weighted_days = ZERO
    unknown_date = False
    for lot in position.lots:
        if remaining <= ZERO:
            break
        consumed = min(lot.quantity, remaining)
        try:
            age = (date.fromisoformat(trade_date) - date.fromisoformat(lot.acquired_date)).days
        except ValueError:
            unknown_date = True
        else:
            weighted_days += Decimal(max(age, 0)) * consumed
        remaining -= consumed
    holding_days = (
        None
        if executed == ZERO or remaining > ZERO or unknown_date
        else weighted_days / executed
    )
    detail: dict[str, object] = {
        "holding_days": None if holding_days is None else str(holding_days),
        "holding_days_status": (
            "derived_from_frozen_lots"
            if holding_days is not None
            else "opening_lot_date_unknown" if unknown_date else "unavailable"
        ),
        "net_proceeds": str(net_proceeds),
    }
    if cost_basis_known:
        cost_basis = position.average_cost * executed
        detail["realized_pnl"] = str(net_proceeds - cost_basis)
        detail["cost_basis"] = str(cost_basis)
    else:
        detail["cost_basis_status"] = "opening_cost_unknown"
    return detail


def _execute_order(conn: sqlite3.Connection, track_name: str, track: _Track, row: Mapping[str, object], day: str, cost_model: CostModel, events: list[_Event], universe_snapshot_id: str, price_adjustments: Mapping[str, str]) -> None:
    order = _decision(row)
    on_time, reasons = _order_is_on_time(conn, row)
    if not on_time:
        _mark_incomplete(track, reasons[0])
        _append(events, track, track=track_name, source_type="decision_order", source_id=order.decision_id, intent_source=str(row["intent_source"]), decision_date=str(row["as_of_date"]), execution_date=day, symbol=order.symbol, action=order.action, requested_quantity=None, filled_quantity=None, requested_weight=order.target_weight, fill_price=None, gross_amount=None, commission=None, stamp_duty=None, fees=None, slippage=None, execution_status="unavailable", reason_codes=reasons, detail={})
        return
    if track_name == "shadow":
        member = conn.execute("SELECT eligible, classification_status FROM universe_members WHERE snapshot_id = ? AND symbol = ?", (universe_snapshot_id, order.symbol)).fetchone()
        if member is None or not member["eligible"] or member["classification_status"] != "verified":
            reason = f"outside_frozen_universe:{order.symbol}"
            _mark_incomplete(track, reason)
            _append(events, track, track=track_name, source_type="decision_order", source_id=order.decision_id, intent_source=str(row["intent_source"]), decision_date=str(row["as_of_date"]), execution_date=day, symbol=order.symbol, action=order.action, requested_quantity=None, filled_quantity=None, requested_weight=order.target_weight, fill_price=None, gross_amount=None, commission=None, stamp_duty=None, fees=None, slippage=None, execution_status="unavailable", reason_codes=(reason,), detail={})
            return
    bar = _price_bar(conn, order.symbol, day, price_adjustments)
    if bar is None and order.action != "repay_debt":
        _mark_incomplete(track, f"missing_open:{order.symbol}")
        _append(events, track, track=track_name, source_type="decision_order", source_id=order.decision_id, intent_source=str(row["intent_source"]), decision_date=str(row["as_of_date"]), execution_date=day, symbol=order.symbol, action=order.action, requested_quantity=None, filled_quantity=None, requested_weight=order.target_weight, fill_price=None, gross_amount=None, commission=None, stamp_duty=None, fees=None, slippage=None, execution_status="unavailable", reason_codes=("price_unavailable",), detail={})
        return
    if bar is None:
        bar = PriceBar(order.symbol, day, None, ZERO, ZERO, ZERO, None, None)
    nav, missing_open = _opening_nav(conn, track.state, day, price_adjustments)
    if nav is None:
        reasons = tuple(f"missing_open_for_nav:{symbol}" for symbol in missing_open)
        for reason in reasons:
            _mark_incomplete(track, reason)
        _append(events, track, track=track_name, source_type="decision_order", source_id=order.decision_id, intent_source=str(row["intent_source"]), decision_date=str(row["as_of_date"]), execution_date=day, symbol=order.symbol, action=order.action, requested_quantity=None, filled_quantity=None, requested_weight=order.target_weight, fill_price=None, gross_amount=None, commission=None, stamp_duty=None, fees=None, slippage=None, execution_status="unavailable", reason_codes=reasons, detail={})
        return
    state_before = track.state
    outcome = execute_at_open(track.state, order, bar, nav, cost_model)
    track.state = outcome.state
    detail = {}
    if order.action in {"exit", "trim"} and outcome.filled_quantity > ZERO:
        detail = _realized_sell_detail(
            state_before, order.symbol, outcome.filled_quantity, day,
            outcome.gross_amount - outcome.fees,
            cost_basis_known=order.symbol not in track.unknown_cost_symbols,
        )
    if order.symbol not in track.state.positions:
        track.unknown_cost_symbols.discard(order.symbol)
    _append(events, track, track=track_name, source_type="decision_order", source_id=order.decision_id, intent_source=str(row["intent_source"]), decision_date=str(row["as_of_date"]), execution_date=day, symbol=order.symbol, action=order.action, requested_quantity=outcome.requested_quantity, filled_quantity=outcome.filled_quantity, requested_weight=order.target_weight, fill_price=outcome.fill_price, gross_amount=outcome.gross_amount, commission=outcome.commission, stamp_duty=outcome.stamp_duty, fees=outcome.fees, slippage=outcome.slippage, execution_status=_status(outcome.status), reason_codes=outcome.reason_codes, detail=detail)


def _mark_values(conn: sqlite3.Connection, state: PortfolioState, day: str, price_adjustments: Mapping[str, str]) -> tuple[dict[str, Decimal | None], Decimal | None, tuple[str, ...]]:
    prices: dict[str, Decimal | None] = {}
    market_value = ZERO
    missing: list[str] = []
    for symbol, position in state.positions.items():
        row = _exact_price_row(conn, symbol, day, price_adjustments)
        if row is None or row["close"] is None or Decimal(row["close"]) <= ZERO:
            prices[symbol] = None
            missing.append(symbol)
        else:
            price = Decimal(row["close"])
            prices[symbol] = price
            market_value += position.quantity * price
    if missing:
        return prices, None, tuple(sorted(missing))
    return prices, state.cash + market_value - state.debt, ()


def _opening_nav(conn: sqlite3.Connection, state: PortfolioState, day: str, price_adjustments: Mapping[str, str]) -> tuple[Decimal | None, tuple[str, ...]]:
    market_value = ZERO
    missing: list[str] = []
    for symbol, position in state.positions.items():
        row = _exact_price_row(conn, symbol, day, price_adjustments)
        if row is None or row["open"] is None or Decimal(row["open"]) <= ZERO:
            missing.append(symbol)
            continue
        market_value += position.quantity * Decimal(row["open"])
    if missing:
        return None, tuple(sorted(missing))
    return state.cash + market_value - state.debt, ()


def _execute_actual(conn: sqlite3.Connection, track: _Track, account_id: str, day: str, events: list[_Event]) -> None:
    for row in conn.execute("SELECT * FROM trades WHERE account_id = ? AND trade_date = ? ORDER BY traded_at, source_row, trade_id", (account_id, day)):
        trade = trade_from_row(row)
        state_before = track.state
        outcome = apply_trade(track.state, trade, enforce_t1=False, allow_negative_cash=True)
        track.state = outcome.state
        if track.state.cash < ZERO:
            _mark_incomplete(track, "actual_negative_cash")
        if outcome.decision != "executed":
            _mark_incomplete(track, f"actual_trade_{outcome.reason_code}:{trade.trade_id}")
        detail: dict[str, object] = {"settlement_amount": str(trade.settlement_amount)}
        executed_sell = abs(outcome.executed_quantity)
        if trade.business_type in {"cash_sell", "repayment_sell"} and executed_sell > ZERO:
            requested = abs(trade.quantity)
            proceeds = abs(trade.settlement_amount) * executed_sell / requested
            detail.update(_realized_sell_detail(
                state_before, trade.symbol, executed_sell, day, proceeds,
                cost_basis_known=trade.symbol not in track.unknown_cost_symbols,
            ))
        if trade.symbol not in track.state.positions:
            track.unknown_cost_symbols.discard(trade.symbol)
        _append(events, track, track="actual", source_type="trade", source_id=trade.trade_id, intent_source="broker_execution", decision_date=trade.trade_date, execution_date=day, symbol=trade.symbol, action=trade.business_type, requested_quantity=trade.quantity, filled_quantity=outcome.executed_quantity, requested_weight=None, fill_price=trade.price, gross_amount=abs(trade.settlement_amount), commission=trade.fee, stamp_duty=ZERO, fees=trade.fee, slippage=ZERO, execution_status=_status(outcome.decision), reason_codes=(outcome.reason_code,), detail=detail)


def _execute_filtered_proxy(conn: sqlite3.Connection, track: _Track, request: ComparisonRequest, day: str, events: list[_Event], price_adjustments: Mapping[str, str]) -> None:
    prices: dict[str, Decimal] = {}
    for symbol in track.state.positions:
        adjustment = price_adjustments.get(symbol)
        row = None if adjustment is None else conn.execute(
            "SELECT * FROM market_prices WHERE symbol = ? AND trade_date < ? AND adjustment = ? "
            "ORDER BY trade_date DESC LIMIT 1",
            (symbol, day, adjustment),
        ).fetchone()
        if row is not None and row["close"] is not None:
            prices[symbol] = Decimal(row["close"])
    _mark_incomplete(track, "execution_derived_intent_limitation")
    for row in conn.execute("SELECT * FROM trades WHERE account_id = ? AND trade_date = ? ORDER BY traded_at, source_row, trade_id", (request.account_id, day)):
        trade = trade_from_row(row)
        prices[trade.symbol] = trade.price
        if trade.business_type in {"cash_buy", "financing_buy"}:
            classes = classifications_as_of(conn, day)
            decision = evaluate_buy(track.state, trade, prices, classes, request.rules, mode="full_rules")
            if not decision.allowed:
                _append(events, track, track="filtered", source_type="trade", source_id=trade.trade_id, intent_source="execution-derived-intent", decision_date=None, execution_date=day, symbol=trade.symbol, action=trade.business_type, requested_quantity=trade.quantity, filled_quantity=ZERO, requested_weight=None, fill_price=trade.price, gross_amount=abs(trade.settlement_amount), commission=trade.fee, stamp_duty=ZERO, fees=trade.fee, slippage=ZERO, execution_status="blocked", reason_codes=decision.reason_codes, detail=decision.detail)
                continue
        state_before = track.state
        outcome = apply_trade(track.state, trade, enforce_t1=True, allow_negative_cash=False)
        track.state = outcome.state
        if outcome.decision != "executed":
            _mark_incomplete(track, f"filtered_proxy_{outcome.reason_code}:{trade.trade_id}")
        detail: dict[str, object] = {}
        executed_sell = abs(outcome.executed_quantity)
        if trade.business_type in {"cash_sell", "repayment_sell"} and executed_sell > ZERO:
            requested = abs(trade.quantity)
            proceeds = abs(trade.settlement_amount) * executed_sell / requested
            detail = _realized_sell_detail(
                state_before, trade.symbol, executed_sell, day, proceeds,
                cost_basis_known=trade.symbol not in track.unknown_cost_symbols,
            )
        if trade.symbol not in track.state.positions:
            track.unknown_cost_symbols.discard(trade.symbol)
        _append(events, track, track="filtered", source_type="trade", source_id=trade.trade_id, intent_source="execution-derived-intent", decision_date=None, execution_date=day, symbol=trade.symbol, action=trade.business_type, requested_quantity=trade.quantity, filled_quantity=outcome.executed_quantity, requested_weight=None, fill_price=trade.price, gross_amount=abs(trade.settlement_amount), commission=trade.fee, stamp_duty=ZERO, fees=trade.fee, slippage=ZERO, execution_status=_status(outcome.decision), reason_codes=(outcome.reason_code,), detail=detail)


def _process_decision_orders(conn: sqlite3.Connection, track_name: str, track: _Track, orders: list[dict[str, object]], day: str, cost_model: CostModel, events: list[_Event], universe_snapshot_id: str, price_adjustments: Mapping[str, str]) -> bool:
    day_orders = [row for row in orders if str(row["valid_from"]) <= day <= str(row["valid_until"])]
    if not day_orders:
        return False
    priority = {"exit": 0, "trim": 0, "repay_debt": 1, "buy": 2, "add": 2, "hold": 3}
    for row in sorted(day_orders, key=lambda item: (str(item["batch_id"]), priority.get(str(item["action"]), 4), int(item["sequence_no"]), str(item["decision_id"]))):
        _execute_order(conn, track_name, track, row, day, cost_model, events, universe_snapshot_id, price_adjustments)
    return True


def _choose_batch(
    batches: Sequence[Mapping[str, object]],
    orders: Sequence[Mapping[str, object]],
    day: str,
    *,
    prefer_pretrade: bool = False,
) -> Mapping[str, object] | None:
    """Choose one point-in-time batch; an exact empty batch is an explicit hold."""
    applicable = [
        batch for batch in batches
        if str(batch["next_session_date"]) <= day
        and (
            str(batch["next_session_date"]) == day
            or any(
                str(order["batch_id"]) == str(batch["batch_id"])
                and str(order["valid_from"]) <= day <= str(order["valid_until"])
                for order in orders
            )
        )
    ]
    if not applicable:
        return None

    def publication_instant(batch: Mapping[str, object]) -> datetime:
        parsed = datetime.fromisoformat(str(batch["cutoff_ts"]))
        if parsed.tzinfo is None:
            raise ValueError("decision cutoff must be timezone-aware")
        return parsed.astimezone(timezone.utc)

    return max(applicable, key=lambda batch: (
        prefer_pretrade and str(batch["intent_source"]) in {"pretrade-plan", "broker-order-export"},
        str(batch["next_session_date"]) == day,
        publication_instant(batch), str(batch["batch_id"]),
    ))


def _persist_rule(conn: sqlite3.Connection, rules: Rules) -> None:
    conn.execute("INSERT INTO rule_versions(rule_id, rules_json, rules_sha256, created_at) VALUES(?, ?, ?, ?) ON CONFLICT(rule_id) DO NOTHING", (rules.rule_id, json.dumps(rules.to_dict(), ensure_ascii=True, sort_keys=True), rules.content_sha256, _utc_now()))


def _load_persisted_result(
    conn: sqlite3.Connection, run_id: str, input_sha256: str
) -> ComparisonResult | None:
    run = conn.execute(
        "SELECT status, error FROM comparison_runs WHERE run_id = ? AND input_sha256 = ?",
        (run_id, input_sha256),
    ).fetchone()
    if run is None:
        return None
    rows = conn.execute(
        "SELECT track, trade_date, complete, net_asset, missing_data_json "
        "FROM comparison_daily_portfolios WHERE run_id = ? ORDER BY trade_date, track",
        (run_id,),
    ).fetchall()
    if not rows:
        reasons = tuple(filter(None, str(run["error"] or "").split(";")))
        return ComparisonResult(
            run_id,
            input_sha256,
            str(run["status"]),
            MappingProxyType({
                "actual": "incomplete",
                "actual_execution": "unverified",
                "filtered": "unavailable",
                "shadow": "unavailable",
                "hold": "incomplete",
            }),
            reasons,
        )
    latest: dict[str, sqlite3.Row] = {}
    reasons_set: set[str] = set()
    for row in rows:
        latest[str(row["track"])] = row
        reasons_set.update(str(reason) for reason in json.loads(row["missing_data_json"]))
    track_status = {
        track: "success" if track in latest and bool(latest[track]["complete"]) else "incomplete"
        for track in TRACKS
    }
    shadow_unavailable_reasons = {
        "shadow_leveraged_opening_unavailable", "opening_market_value_missing",
    }
    if shadow_unavailable_reasons & reasons_set:
        track_status["shadow"] = "unavailable"
    track_status["actual_execution"] = (
        "verified" if track_status["actual"] == "success" else "unverified"
    )
    return ComparisonResult(
        run_id,
        input_sha256,
        str(run["status"]),
        MappingProxyType(track_status),
        tuple(sorted(reasons_set)),
    )


def _persist(
    conn: sqlite3.Connection,
    request: ComparisonRequest,
    run_id: str,
    input_sha256: str,
    opening: dict[str, object],
    events: Sequence[_Event],
    daily: Sequence[_Daily],
    status: str,
    scoring_manifest: Mapping[str, object],
    error: str | None = None,
) -> None:
    opening_state = opening["snapshot"]
    conn.execute("INSERT INTO comparison_runs(run_id, account_id, date_from, date_to, opening_snapshot_date, opening_state_json, opening_state_sha256, universe_snapshot_id, rule_id, cost_model_json, input_sha256, sample_label, status, started_at, completed_at, error) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (run_id, request.account_id, request.date_from, request.date_to, request.opening_snapshot_date, json.dumps(opening, ensure_ascii=True, sort_keys=True), _canonical_hash(opening), request.universe_snapshot_id, request.rules.rule_id, json.dumps({key: None if value is None else str(value) for key, value in request.cost_model.__dict__.items()}, sort_keys=True), input_sha256, request.sample_label, status, _utc_now(), _utc_now(), error))
    manifest_detail = dict(scoring_manifest)
    manifest_detail["input_sha256"] = input_sha256
    manifest_event = _Event(
        track="actual",
        sequence_no=max(
            (event.sequence_no for event in events if event.track == "actual"),
            default=0,
        ) + 1,
        source_type="scoring_manifest",
        source_id=_canonical_hash(scoring_manifest),
        intent_source="comparison_manifest",
        decision_date=None,
        execution_date=None,
        symbol=None,
        action="scoring_manifest",
        requested_quantity=None,
        filled_quantity=None,
        requested_weight=None,
        fill_price=None,
        gross_amount=None,
        commission=None,
        stamp_duty=None,
        fees=None,
        slippage=None,
        execution_status="filled",
        reason_codes=(),
        detail=manifest_detail,
    )
    for event in (*events, manifest_event):
        conn.execute("INSERT INTO comparison_events(run_id, track, sequence_no, source_type, source_id, intent_source, decision_date, execution_date, symbol, action, requested_quantity, filled_quantity, requested_weight, fill_price, gross_amount, commission, stamp_duty, fees, slippage, execution_status, reason_codes_json, detail_json) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (run_id, event.track, event.sequence_no, event.source_type, event.source_id, event.intent_source, event.decision_date, event.execution_date, event.symbol, event.action, None if event.requested_quantity is None else str(event.requested_quantity), None if event.filled_quantity is None else str(event.filled_quantity), None if event.requested_weight is None else str(event.requested_weight), None if event.fill_price is None else str(event.fill_price), None if event.gross_amount is None else str(event.gross_amount), None if event.commission is None else str(event.commission), None if event.stamp_duty is None else str(event.stamp_duty), None if event.fees is None else str(event.fees), None if event.slippage is None else str(event.slippage), event.execution_status, json.dumps(event.reason_codes), json.dumps(event.detail, ensure_ascii=True, sort_keys=True)))
    for item in daily:
        conn.execute("INSERT INTO comparison_daily_portfolios(run_id, track, trade_date, cash, debt, market_value, net_asset, external_flow, drawdown, complete, missing_data_json) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (run_id, item.track, item.trade_date, str(item.state.cash), str(item.state.debt), None if item.market_value is None else str(item.market_value), None if item.net_asset is None else str(item.net_asset), str(item.external_flow), None if item.drawdown is None else str(item.drawdown), int(item.complete), json.dumps(item.missing)))
        for symbol, position in item.state.positions.items():
            price = item.prices.get(symbol)
            conn.execute("INSERT INTO comparison_daily_positions(run_id, track, trade_date, symbol, quantity, average_cost, market_price, market_value, complete) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)", (run_id, item.track, item.trade_date, symbol, str(position.quantity), None if symbol in item.unknown_cost_symbols else str(position.average_cost), None if price is None else str(price), None if price is None else str(position.quantity * price), int(item.complete and price is not None)))


def _reconcile_actual(conn: sqlite3.Connection, request: ComparisonRequest, track: _Track, price_adjustments: Mapping[str, str]) -> None:
    snapshot = conn.execute("SELECT * FROM account_snapshots WHERE account_id = ? AND as_of_date = ?", (request.account_id, request.date_to)).fetchone()
    if snapshot is None or snapshot["verification_status"] != "verified" or any(snapshot[field] is None for field in ("cash", "debt", "net_asset")):
        _mark_incomplete(track, "closing_snapshot_missing_or_unverified")
        return
    prices, nav, missing = _mark_values(conn, track.state, request.date_to, price_adjustments)
    if missing or nav is None:
        _mark_incomplete(track, "closing_price_missing")
        return
    tolerance = Decimal(snapshot["reconciliation_tolerance"])
    expected = {"cash": Decimal(snapshot["cash"]), "debt": Decimal(snapshot["debt"]), "net_asset": Decimal(snapshot["net_asset"])}
    actual = {"cash": track.state.cash, "debt": track.state.debt, "net_asset": nav}
    if any(abs(actual[name] - expected[name]) > tolerance for name in expected):
        _mark_incomplete(track, "closing_account_reconciliation_mismatch")
    closing_positions = conn.execute("SELECT symbol, quantity FROM account_snapshot_positions WHERE account_id = ? AND as_of_date = ?", (request.account_id, request.date_to)).fetchall()
    if any(row["verification_status"] != "verified" for row in conn.execute("SELECT verification_status FROM account_snapshot_positions WHERE account_id = ? AND as_of_date = ?", (request.account_id, request.date_to))):
        _mark_incomplete(track, "closing_position_unverified")
        return
    if not closing_positions and Decimal(snapshot["stock_market_value"] or "-1") != ZERO:
        _mark_incomplete(track, "closing_position_evidence_missing")
        return
    expected_positions = {row["symbol"]: Decimal(row["quantity"]) for row in closing_positions}
    actual_positions = {symbol: item.quantity for symbol, item in track.state.positions.items()}
    if expected_positions != actual_positions:
        _mark_incomplete(track, "closing_position_reconciliation_mismatch")


def run_comparison(conn: sqlite3.Connection, request: ComparisonRequest) -> ComparisonResult:
    if request.sample_label not in {"backfill_unverified", "forward"}:
        raise ValueError("sample_label must be backfill_unverified or forward")
    if request.date_from > request.date_to:
        raise ValueError("date_from must not be after date_to")
    _validate_trading_dates(request)
    _validate_attribution_tolerance(request)
    with exclusive_lock(_database_lock_path(conn), 5):
        conn.execute("BEGIN IMMEDIATE")
        try:
            opening_state, opening_complete, opening, opening_reasons = _opening_state(conn, request)
            actual_batches = _active_batches(conn, request, "actual")
            filtered_batches = _active_batches(conn, request, "filtered")
            shadow_batches = _active_batches(conn, request, "shadow")
            actual_orders = _orders_for_batches(conn, actual_batches, request)
            filtered_orders = _orders_for_batches(conn, filtered_batches, request)
            shadow_orders = _orders_for_batches(conn, shadow_batches, request)
            raw_required_symbols = _raw_required_symbols(conn, request)
            reachable_symbols = _reachable_symbols(
                conn, request, opening, actual_orders, filtered_orders, shadow_orders
            )
            price_adjustments = _price_adjustments(
                conn, request, reachable_symbols, raw_required_symbols
            )
            scoring_manifest = _scoring_manifest(
                conn,
                request,
                {
                    "actual": actual_batches,
                    "filtered": filtered_batches,
                    "shadow": shadow_batches,
                },
                {
                    "actual": actual_orders,
                    "filtered": filtered_orders,
                    "shadow": shadow_orders,
                },
                reachable_symbols,
                price_adjustments,
            )
            input_sha256 = _input_hash(
                conn, request, opening, actual_batches, filtered_batches, shadow_batches,
                actual_orders, filtered_orders, shadow_orders, raw_required_symbols,
                reachable_symbols, price_adjustments, scoring_manifest,
            )
            run_id = f"comparison_{input_sha256[:24]}"
            persisted = _load_persisted_result(conn, run_id, input_sha256)
            if persisted is not None:
                conn.commit()
                return persisted
            _persist_rule(conn, request.rules)
            if opening_state is None:
                status = "incomplete"
                result = ComparisonResult(run_id, input_sha256, status, MappingProxyType({"actual": "incomplete", "actual_execution": "unverified", "filtered": "unavailable", "shadow": "unavailable", "hold": "incomplete"}), opening_reasons)
                _persist(
                    conn, request, run_id, input_sha256, opening, (), (), status,
                    scoring_manifest, ";".join(opening_reasons),
                )
                conn.commit()
                return result
            opening_values = [_decimal(row["market_value"]) for row in opening["positions"]]
            opening_market_missing = any(value is None for value in opening_values)
            opening_market_value = sum((value for value in opening_values if value is not None), start=ZERO)
            shadow_cash = Decimal(opening["snapshot"]["net_asset"]) - opening_market_value
            shadow_unavailable = shadow_cash < ZERO or opening_market_missing
            opening_unknown_costs = {
                str(row["symbol"])
                for row in opening["positions"]
                if row.get("average_cost") is None and _decimal(row.get("quantity")) not in {None, ZERO}
            }
            tracks = {
                "actual": _Track(opening_state, opening_complete, unknown_cost_symbols=set(opening_unknown_costs)),
                "filtered": _Track(opening_state, opening_complete, unknown_cost_symbols=set(opening_unknown_costs)),
                "hold": _Track(opening_state, opening_complete, unknown_cost_symbols=set(opening_unknown_costs)),
                "shadow": _Track(
                    _new_state(opening_state, cash=max(shadow_cash, ZERO), debt=ZERO),
                    opening_complete and not shadow_unavailable,
                    unknown_cost_symbols=set(opening_unknown_costs),
                ),
            }
            if shadow_unavailable:
                _mark_incomplete(tracks["shadow"], "opening_market_value_missing" if opening_market_missing else "shadow_leveraged_opening_unavailable")
            for track in tracks.values():
                for reason in opening_reasons:
                    _mark_incomplete(track, reason)
            for symbol in _missing_required_raw_symbols(conn, request, raw_required_symbols):
                reason = f"required_raw_price_missing:{symbol}"
                for track in tracks.values():
                    _mark_incomplete(track, reason)
            events: list[_Event] = []
            daily: list[_Daily] = []
            cash_schedule, unavailable_cash = _schedule_rows(conn, request, "cash_events")
            action_schedule, unavailable_actions = _schedule_rows(conn, request, "corporate_actions")
            for reason in unavailable_cash + unavailable_actions:
                for name, track in tracks.items():
                    if name == "shadow" and shadow_unavailable:
                        continue
                    _mark_incomplete(track, reason)
            for day in _trade_days(conn, request):
                for track in tracks.values():
                    track.external_flow = ZERO
                active_tracks = tracks if not shadow_unavailable else {name: track for name, track in tracks.items() if name != "shadow"}
                _apply_cash_and_actions(active_tracks, day, events, cash_schedule[day], action_schedule[day])
                _apply_counterfactual_interest(tracks, day, request.cost_model, events)
                _execute_actual(conn, tracks["actual"], request.account_id, day, events)
                chosen = _choose_batch(
                    filtered_batches, filtered_orders, day, prefer_pretrade=True
                )
                chosen_orders = [] if chosen is None else [order for order in filtered_orders if str(order["batch_id"]) == str(chosen["batch_id"])]
                if chosen is None:
                    _execute_filtered_proxy(conn, tracks["filtered"], request, day, events, price_adjustments)
                else:
                    _process_decision_orders(conn, "filtered", tracks["filtered"], chosen_orders, day, request.cost_model, events, request.universe_snapshot_id, price_adjustments)
                if not shadow_unavailable:
                    shadow_batch = _choose_batch(shadow_batches, shadow_orders, day)
                    shadow_day_orders = [] if shadow_batch is None else [
                        order for order in shadow_orders
                        if str(order["batch_id"]) == str(shadow_batch["batch_id"])
                    ]
                    if shadow_batch is not None:
                        _process_decision_orders(conn, "shadow", tracks["shadow"], shadow_day_orders, day, request.cost_model, events, request.universe_snapshot_id, price_adjustments)
                for name, track in tracks.items():
                    if name == "shadow" and shadow_unavailable:
                        daily.append(_Daily(name, day, PortfolioState.empty(ZERO, as_of_date=day), None, None, None, track.external_flow, False, tuple(sorted(track.missing)), {}, frozenset()))
                        continue
                    prices, nav, missing_symbols = _mark_values(conn, track.state, day, price_adjustments)
                    missing = tuple(f"missing_close:{symbol}" for symbol in missing_symbols)
                    for reason in missing:
                        _mark_incomplete(track, reason)
                    market_value = None if nav is None else nav - track.state.cash + track.state.debt
                    drawdown = None
                    if nav is not None and track.complete:
                        track.peak = nav if track.peak is None else max(track.peak, nav)
                        drawdown = None if track.peak == ZERO else nav / track.peak - Decimal("1")
                    daily.append(_Daily(name, day, track.state, market_value, nav, drawdown, track.external_flow, track.complete and not missing, tuple(sorted(track.missing | set(missing))), prices, frozenset(track.unknown_cost_symbols)))
            _reconcile_actual(conn, request, tracks["actual"], price_adjustments)
            daily = [
                replace(item, complete=False, missing=tuple(sorted(set(item.missing) | tracks["actual"].missing)))
                if item.track == "actual" and item.trade_date == request.date_to and not tracks["actual"].complete
                else item
                for item in daily
            ]
            track_status = {name: ("success" if track.complete else "incomplete") for name, track in tracks.items()}
            if shadow_unavailable:
                track_status["shadow"] = "unavailable"
            track_status["actual_execution"] = "verified" if tracks["actual"].complete else "unverified"
            reasons = tuple(sorted({reason for track in tracks.values() for reason in track.missing}))
            status = "success" if all(track.complete for track in tracks.values()) else "incomplete"
            _persist(
                conn, request, run_id, input_sha256, opening, events, daily, status,
                scoring_manifest,
            )
            conn.commit()
            return ComparisonResult(run_id, input_sha256, status, MappingProxyType(track_status), reasons)
        except Exception:
            conn.rollback()
            raise
