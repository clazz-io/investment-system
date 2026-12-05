from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Iterable, Mapping
from zoneinfo import ZoneInfo

from .app.calendar import register_utc_clock
from .db import import_transaction
from .models import ZERO, ExecutionResult, PortfolioState, TradeEvent
from .portfolio import BUY_TYPES, SELL_TYPES, apply_trade
from .risk import InstrumentClassification, Rules, evaluate_buy


SCENARIOS = ("actual", "no_leverage", "red_gate", "full_rules")


@dataclass(frozen=True)
class ReplayRequest:
    account_id: str
    date_from: str
    date_to: str
    rules: Rules
    initial_state: PortfolioState | None
    sample_label: str
    initial_state_verified: bool


@dataclass(frozen=True)
class ReplayEvent:
    sequence_no: int
    trade_id: str
    trade_date: str
    symbol: str
    decision: str
    executed_quantity: Decimal
    reason_code: str
    detail: str


@dataclass(frozen=True)
class DailyPortfolio:
    trade_date: str
    cash: Decimal
    debt: Decimal
    market_value: Decimal
    net_asset: Decimal
    drawdown: Decimal | None
    complete: bool
    missing_symbols: tuple[str, ...]


@dataclass(frozen=True)
class ScenarioResult:
    name: str
    final_state: PortfolioState
    events: tuple[ReplayEvent, ...]
    daily: tuple[DailyPortfolio, ...]


@dataclass(frozen=True)
class ReplayResult:
    run_id: str
    input_sha256: str
    rule_id: str
    status: str
    actual_fidelity_complete: bool
    scenarios: Mapping[str, ScenarioResult]


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def trade_from_row(row: sqlite3.Row) -> TradeEvent:
    return TradeEvent(
        trade_id=row["trade_id"],
        traded_at=row["traded_at"],
        trade_date=row["trade_date"],
        symbol=row["symbol"],
        name=row["name"],
        business_type=row["business_type"],
        quantity=Decimal(row["quantity"]),
        price=Decimal(row["price"]),
        settlement_amount=Decimal(row["settlement_amount"]),
        fee=None if row["fee"] is None else Decimal(row["fee"]),
        financing=bool(row["financing"]),
    )


def serialize_state(state: PortfolioState) -> dict[str, object]:
    return {
        "cash": str(state.cash),
        "debt": str(state.debt),
        "as_of_date": state.as_of_date,
        "positions": {
            symbol: {
                "name": position.name,
                "quantity": str(position.quantity),
                "average_cost": str(position.average_cost),
                "lots": [
                    {"acquired_date": lot.acquired_date, "quantity": str(lot.quantity)}
                    for lot in position.lots
                ],
            }
            for symbol, position in sorted(state.positions.items())
        },
    }


def _canonical_hash(payload: object) -> str:
    encoded = json.dumps(
        payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _quote_rows(
    conn: sqlite3.Connection, day: str, *, prior_session: bool = False,
    symbols: tuple[str, ...] | None = None, known_at: str | None = None, full_bar: bool = False,
) -> list[sqlite3.Row]:
    comparison = "<" if prior_session else "<="
    filters = [f"trade_date {comparison} ?"]
    params: list[str] = [day]
    if symbols is not None:
        filters.append("symbol IN (SELECT value FROM json_each(?))")
        params.append(json.dumps(symbols))
    if known_at is not None:
        filters.append("utc_instant(ingested_at) <= ?")
        params.append(known_at)
    columns = "symbol, trade_date, close, adjustment, source, ingested_at"
    if full_bar:
        columns += ", open, high, low, volume"
    return conn.execute(
        f"WITH quotes AS (SELECT {columns}, "
        "ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY trade_date DESC, "
        "CASE WHEN adjustment='qfq' THEN 0 ELSE 1 END, adjustment) AS rn "
        "FROM market_prices WHERE " + " AND ".join(filters) + ") "
        f"SELECT {columns} FROM quotes WHERE rn=1 ORDER BY symbol", params,
    ).fetchall()


def _prices(rows: list[sqlite3.Row]) -> dict[str, Decimal]:
    return {row["symbol"]: Decimal(row["close"]) for row in rows}


def prices_as_of(conn: sqlite3.Connection, as_of_date: str) -> dict[str, Decimal]:
    return _prices(_quote_rows(conn, as_of_date))


def _classification_rows(
    conn: sqlite3.Connection, day: str, *, symbols: tuple[str, ...] | None = None,
    known_at: str | None = None,
) -> list[sqlite3.Row]:
    filters = ["valid_from <= ?", "(valid_to IS NULL OR valid_to >= ?)"]
    params = [day, day]
    if symbols is not None:
        filters.append("symbol IN (SELECT value FROM json_each(?))")
        params.append(json.dumps(symbols))
    if known_at is not None:
        filters.append("utc_instant(known_at) <= ?")
        params.append(known_at)
    version_order = "julianday(known_at)" if known_at is None else "utc_instant(known_at)"
    return conn.execute(
        "SELECT * FROM instrument_classifications WHERE " + " AND ".join(filters) +
        f" ORDER BY symbol, valid_from, {version_order}, classification_id", params,
    ).fetchall()


def classifications_from_rows(rows: Iterable[sqlite3.Row]) -> dict[str, InstrumentClassification]:
    return {
        row["symbol"]: InstrumentClassification(
            symbol=row["symbol"],
            stock_type=row["stock_type"],
            framework_bucket=row["framework_bucket"],
            industry=row["industry"],
            industry_chain=row["industry_chain"],
            profit_driver=row["profit_driver"],
            verified=row["verification_status"] == "verified",
            source=row["source"],
        )
        for row in rows
    }


def classifications_as_of(conn: sqlite3.Connection, as_of_date: str) -> dict[str, InstrumentClassification]:
    return classifications_from_rows(_classification_rows(conn, as_of_date))


def market_inputs_at(
    conn: sqlite3.Connection, day: str, symbols: tuple[str, ...], cutoff: datetime, *, last_quote_day: str | None = None,
) -> tuple[dict[str, sqlite3.Row], dict[str, sqlite3.Row]]:
    """Select session marks and effective classifications visible at an instant."""
    if cutoff.tzinfo is None or cutoff.utcoffset() is None:
        raise ValueError("market cutoff requires an explicit timezone")
    register_utc_clock(conn)
    stamp = cutoff.astimezone(timezone.utc).isoformat(timespec="microseconds")
    prices = _quote_rows(conn, last_quote_day or day, symbols=symbols, known_at=stamp, full_bar=True)
    classes = _classification_rows(conn, day, symbols=symbols, known_at=stamp)
    return ({row["symbol"]: row for row in prices}, {row["symbol"]: row for row in classes})


def _market_timestamp(trade: TradeEvent) -> datetime:
    stamp = datetime.fromisoformat(trade.traded_at)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=ZoneInfo("Asia/Shanghai"))
    return stamp.astimezone(timezone.utc)


@dataclass
class _ReplayInputs:
    opening_prices: dict[str, Decimal]
    closing_prices: dict[str, dict[str, Decimal]]
    execution_prices: dict[str, dict[str, Decimal]]
    classifications: dict[str, dict[str, InstrumentClassification]]
    sha256: str


def _replay_inputs(
    conn: sqlite3.Connection, request: ReplayRequest, ordered_days: list[str],
    trades_by_day: dict[str, list[TradeEvent]],
) -> _ReplayInputs:
    initial = request.initial_state
    assert initial is not None
    trades = [trade for day in ordered_days for trade in trades_by_day.get(day, [])]
    symbols = tuple(sorted(set(initial.positions) | {trade.symbol for trade in trades}))
    opening = _quote_rows(conn, request.date_from, symbols=tuple(initial.positions), prior_session=True)
    digest = {
        "engine": "portfolio-replay-v2",
        "account_id": request.account_id,
        "date_from": request.date_from,
        "date_to": request.date_to,
        "sample_label": request.sample_label,
        "rules": request.rules.to_dict(),
        "initial_state": serialize_state(initial),
        "initial_state_verified": request.initial_state_verified,
        "opening_quotes": [dict(r) for r in opening],
        "trades": [asdict(trade) for trade in trades],
        "days": {},
        "executions": {},
    }
    closing_prices = {}
    execution_prices = {}
    classifications = {}
    for day in ordered_days:
        closes = _quote_rows(conn, day, symbols=symbols)
        closing_prices[day] = _prices(closes)
        digest["days"][day] = _canonical_hash([dict(r) for r in closes])
        # A trade is an observed print at its own timestamp, including when a
        # counterfactual track blocks that trade. Later prints stay invisible.
        prints = {}
        for trade in trades_by_day.get(day, []):
            if trade.business_type in BUY_TYPES | SELL_TYPES and trade.price > ZERO:
                prints[trade.symbol] = trade.price
            if trade.business_type not in BUY_TYPES:
                continue
            cutoff = _market_timestamp(trade).isoformat(timespec="microseconds")
            quotes = _quote_rows(conn, day, prior_session=True, symbols=symbols, known_at=cutoff)
            classes = _classification_rows(conn, day, symbols=symbols, known_at=cutoff)
            execution_prices[trade.trade_id] = _prices(quotes) | prints
            classifications[trade.trade_id] = classifications_from_rows(classes)
            digest["executions"][trade.trade_id] = _canonical_hash({
                "quotes": [dict(row) for row in quotes], "classes": [dict(row) for row in classes],
            })
    return _ReplayInputs(_prices(opening), closing_prices, execution_prices, classifications, _canonical_hash(digest))


def _mark(
    state: PortfolioState,
    prices: Mapping[str, Decimal],
    peak: Decimal | None,
    trade_date: str,
) -> tuple[DailyPortfolio, Decimal | None]:
    market_value = ZERO
    missing: list[str] = []
    for symbol, position in state.positions.items():
        price = prices.get(symbol)
        if price is None:
            missing.append(symbol)
        else:
            market_value += position.quantity * price
    net_asset = state.cash + market_value - state.debt
    complete = not missing
    drawdown: Decimal | None = None
    next_peak = peak
    if complete:
        next_peak = net_asset if peak is None else max(peak, net_asset)
        if next_peak != ZERO:
            drawdown = net_asset / next_peak - Decimal("1")
    return (
        DailyPortfolio(
            trade_date=trade_date,
            cash=state.cash,
            debt=state.debt,
            market_value=market_value,
            net_asset=net_asset,
            drawdown=drawdown,
            complete=complete,
            missing_symbols=tuple(sorted(missing)),
        ),
        next_peak,
    )


def _blocked_event(
    state: PortfolioState,
    reason: str,
    detail: str = "",
) -> ExecutionResult:
    return ExecutionResult(state, "blocked", ZERO, reason, detail)


def _execute_for_scenario(
    scenario: str,
    state: PortfolioState,
    trade: TradeEvent,
    prices: Mapping[str, Decimal],
    classifications: Mapping[str, InstrumentClassification],
    rules: Rules,
) -> ExecutionResult:
    if scenario != "actual" and trade.business_type == "financing_buy":
        return _blocked_event(state, "financing_buy_blocked")
    if trade.business_type in {"cash_buy", "financing_buy"}:
        if scenario == "red_gate":
            risk = evaluate_buy(
                state, trade, prices, classifications, rules, mode="red_gate"
            )
            if not risk.allowed:
                return _blocked_event(
                    state,
                    "|".join(risk.reason_codes),
                    json.dumps(risk.detail, ensure_ascii=False, sort_keys=True),
                )
        elif scenario == "full_rules":
            risk = evaluate_buy(
                state, trade, prices, classifications, rules, mode="full_rules"
            )
            if not risk.allowed:
                return _blocked_event(
                    state,
                    "|".join(risk.reason_codes),
                    json.dumps(risk.detail, ensure_ascii=False, sort_keys=True),
                )
    return apply_trade(
        state,
        trade,
        enforce_t1=scenario != "actual",
        allow_negative_cash=scenario == "actual",
    )


def _persist_rule(conn: sqlite3.Connection, rules: Rules) -> None:
    conn.execute(
        "INSERT INTO rule_versions(rule_id, rules_json, rules_sha256, created_at) "
        "VALUES(?, ?, ?, ?) ON CONFLICT(rule_id) DO NOTHING",
        (
            rules.rule_id,
            json.dumps(rules.to_dict(), ensure_ascii=True, sort_keys=True),
            rules.content_sha256,
            _utc_now(),
        ),
    )


def run_replay(conn: sqlite3.Connection, request: ReplayRequest) -> ReplayResult:
    if request.initial_state is None:
        raise ValueError("initial_state is required for portfolio replay")
    # A dated portfolio includes that session's fills. An undated explicit
    # opening state is supplied by the caller and retains its verification flag.
    if request.initial_state.as_of_date and request.initial_state.as_of_date >= request.date_from:
        raise ValueError("initial_state must be dated before the first replay session")
    if request.sample_label not in {"in_sample", "out_of_sample"}:
        raise ValueError("sample_label must be in_sample or out_of_sample")
    if request.date_from > request.date_to:
        raise ValueError("date_from must not be after date_to")

    # One snapshot for the fingerprint, the scenario inputs and their commit.
    with import_transaction(conn, manage_transaction=not conn.in_transaction):
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        return _run_replay(conn, request)


def _run_replay(conn: sqlite3.Connection, request: ReplayRequest) -> ReplayResult:
    assert request.initial_state is not None
    # SQLite julianday rounds timestamps to milliseconds, which can admit a
    # disclosure or prior-session quote registered just after an execution.
    register_utc_clock(conn)
    trade_rows = conn.execute(
        "SELECT * FROM trades WHERE account_id = ? AND trade_date BETWEEN ? AND ? "
        "ORDER BY source_row, trade_id",
        (request.account_id, request.date_from, request.date_to),
    ).fetchall()
    trades = sorted((trade_from_row(row) for row in trade_rows), key=_market_timestamp)
    days = {
        row[0]
        for row in conn.execute(
            "SELECT DISTINCT trade_date FROM market_prices WHERE trade_date BETWEEN ? AND ?",
            (request.date_from, request.date_to),
        )
    }
    days.update(trade.trade_date for trade in trades)
    ordered_days = sorted(days)
    trades_by_day: dict[str, list[TradeEvent]] = {}
    for trade in trades:
        trades_by_day.setdefault(trade.trade_date, []).append(trade)

    inputs = _replay_inputs(conn, request, ordered_days, trades_by_day)
    input_sha256 = inputs.sha256
    run_id = f"run_{input_sha256[:24]}"
    scenario_results: dict[str, ScenarioResult] = {}
    for scenario in SCENARIOS:
        state = request.initial_state
        events: list[ReplayEvent] = []
        daily: list[DailyPortfolio] = []
        peak: Decimal | None = None
        sequence = 0
        for day in ordered_days:
            for trade in trades_by_day.get(day, []):
                sequence += 1
                outcome = _execute_for_scenario(
                    scenario, state, trade, inputs.execution_prices.get(trade.trade_id, {}),
                    inputs.classifications.get(trade.trade_id, {}), request.rules,
                )
                state = outcome.state
                events.append(
                    ReplayEvent(
                        sequence_no=sequence,
                        trade_id=trade.trade_id,
                        trade_date=trade.trade_date,
                        symbol=trade.symbol,
                        decision=outcome.decision,
                        executed_quantity=outcome.executed_quantity,
                        reason_code=outcome.reason_code,
                        detail=outcome.detail,
                    )
                )
            marked, peak = _mark(state, inputs.closing_prices[day], peak, day)
            daily.append(marked)
        scenario_results[scenario] = ScenarioResult(
            name=scenario,
            final_state=state,
            events=tuple(events),
            daily=tuple(daily),
        )

    actual_fidelity_complete = request.initial_state_verified and all(
        event.decision == "executed"
        for event in scenario_results["actual"].events
    )
    run_status = "success" if actual_fidelity_complete else "incomplete"

    initial_payload = serialize_state(request.initial_state)
    initial_payload["state_verified"] = request.initial_state_verified
    initial_payload["opening_prices"] = {symbol: str(price) for symbol, price in inputs.opening_prices.items()}
    event_columns = "scenario, sequence_no, trade_id, decision, executed_quantity, reason_code, detail"
    event_rows = [
        (name, item.sequence_no, item.trade_id, item.decision, str(item.executed_quantity), item.reason_code, item.detail)
        for name, result in sorted(scenario_results.items()) for item in result.events
    ]
    daily_columns = "scenario, trade_date, cash, debt, market_value, net_asset, drawdown, complete, missing_data_json"
    daily_rows = [
        (name, item.trade_date, str(item.cash), str(item.debt), str(item.market_value), str(item.net_asset),
         None if item.drawdown is None else str(item.drawdown), int(item.complete), json.dumps(item.missing_symbols))
        for name, result in sorted(scenario_results.items()) for item in result.daily
    ]
    stored = conn.execute(
        "SELECT input_sha256, status, initial_state_json FROM replay_runs WHERE run_id=?", (run_id,),
    ).fetchone()
    if stored is None:
        _persist_rule(conn, request.rules)
        now = _utc_now()
        conn.execute(
            "INSERT INTO replay_runs(run_id, account_id, date_from, date_to, rule_id, input_sha256, "
            "initial_state_json, sample_label, status, started_at, completed_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, request.account_id, request.date_from, request.date_to, request.rules.rule_id,
             input_sha256, json.dumps(initial_payload, sort_keys=True), request.sample_label, run_status, now, now),
        )
        conn.executemany(
            f"INSERT INTO replay_events(run_id, {event_columns}) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            ((run_id, *row) for row in event_rows),
        )
        conn.executemany(
            f"INSERT INTO daily_portfolios(run_id, {daily_columns}) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ((run_id, *row) for row in daily_rows),
        )
    else:
        stored_events = conn.execute(
            f"SELECT {event_columns} FROM replay_events WHERE run_id=? ORDER BY scenario, sequence_no", (run_id,),
        )
        stored_days = conn.execute(
            f"SELECT {daily_columns} FROM daily_portfolios WHERE run_id=? ORDER BY scenario, trade_date", (run_id,),
        )
        if (stored["input_sha256"] != input_sha256 or stored["status"] != run_status
                or json.loads(stored["initial_state_json"]) != initial_payload
                or list(map(tuple, stored_events)) != event_rows or list(map(tuple, stored_days)) != daily_rows):
            raise ValueError(f"stored replay conflicts with recomputed results: {run_id}")
    return ReplayResult(
        run_id=run_id,
        input_sha256=input_sha256,
        rule_id=request.rules.rule_id,
        status=run_status,
        actual_fidelity_complete=actual_fidelity_complete,
        scenarios=scenario_results,
    )
