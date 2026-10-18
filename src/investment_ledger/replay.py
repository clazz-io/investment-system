from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Mapping

from .models import ZERO, ExecutionResult, PortfolioState, Position, TradeEvent
from .portfolio import apply_trade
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
        payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def prices_as_of(conn: sqlite3.Connection, as_of_date: str) -> dict[str, Decimal]:
    rows = conn.execute(
        "WITH ranked AS ("
        " SELECT symbol, close, ROW_NUMBER() OVER ("
        "  PARTITION BY symbol ORDER BY trade_date DESC, "
        "  CASE WHEN adjustment = 'qfq' THEN 0 ELSE 1 END"
        " ) AS rn FROM market_prices WHERE trade_date <= ?"
        ") SELECT symbol, close FROM ranked WHERE rn = 1",
        (as_of_date,),
    ).fetchall()
    return {row["symbol"]: Decimal(row["close"]) for row in rows}


def classifications_as_of(
    conn: sqlite3.Connection,
    as_of_date: str,
) -> dict[str, InstrumentClassification]:
    rows = conn.execute(
        "SELECT * FROM instrument_classifications "
        "WHERE valid_from <= ? AND (valid_to IS NULL OR valid_to >= ?) "
        "ORDER BY symbol, valid_from",
        (as_of_date, as_of_date),
    ).fetchall()
    output: dict[str, InstrumentClassification] = {}
    for row in rows:
        output[row["symbol"]] = InstrumentClassification(
            symbol=row["symbol"],
            stock_type=row["stock_type"],
            framework_bucket=row["framework_bucket"],
            industry=row["industry"],
            industry_chain=row["industry_chain"],
            profit_driver=row["profit_driver"],
            verified=row["verification_status"] == "verified",
            source=row["source"],
        )
    return output


def _input_hash(
    conn: sqlite3.Connection,
    request: ReplayRequest,
    trades: list[TradeEvent],
) -> str:
    price_rows = [
        dict(row)
        for row in conn.execute(
            "SELECT symbol, trade_date, high, low, close, adjustment, source "
            "FROM market_prices WHERE trade_date BETWEEN ? AND ? "
            "ORDER BY symbol, trade_date, adjustment",
            (request.date_from, request.date_to),
        )
    ]
    class_rows = [
        dict(row)
        for row in conn.execute(
            "SELECT symbol, valid_from, valid_to, stock_type, framework_bucket, industry, "
            "industry_chain, profit_driver, verification_status, source "
            "FROM instrument_classifications "
            "WHERE valid_from <= ? AND (valid_to IS NULL OR valid_to >= ?) "
            "ORDER BY symbol, valid_from",
            (request.date_to, request.date_from),
        )
    ]
    payload = {
        "account_id": request.account_id,
        "date_from": request.date_from,
        "date_to": request.date_to,
        "sample_label": request.sample_label,
        "rules": request.rules.to_dict(),
        "initial_state": serialize_state(request.initial_state),
        "initial_state_verified": request.initial_state_verified,
        "trades": [
            {
                "trade_id": item.trade_id,
                "traded_at": item.traded_at,
                "symbol": item.symbol,
                "business_type": item.business_type,
                "quantity": str(item.quantity),
                "price": str(item.price),
                "settlement_amount": str(item.settlement_amount),
                "fee": None if item.fee is None else str(item.fee),
            }
            for item in trades
        ],
        "prices": price_rows,
        "classifications": class_rows,
    }
    return _canonical_hash(payload)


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
    if request.sample_label not in {"in_sample", "out_of_sample"}:
        raise ValueError("sample_label must be in_sample or out_of_sample")
    if request.date_from > request.date_to:
        raise ValueError("date_from must not be after date_to")

    trade_rows = conn.execute(
        "SELECT * FROM trades WHERE account_id = ? AND trade_date BETWEEN ? AND ? "
        "ORDER BY traded_at, source_row, trade_id",
        (request.account_id, request.date_from, request.date_to),
    ).fetchall()
    trades = [trade_from_row(row) for row in trade_rows]
    input_sha256 = _input_hash(conn, request, trades)
    run_id = f"run_{input_sha256[:24]}"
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

    scenario_results: dict[str, ScenarioResult] = {}
    for scenario in SCENARIOS:
        state = request.initial_state
        events: list[ReplayEvent] = []
        daily: list[DailyPortfolio] = []
        peak: Decimal | None = None
        sequence = 0
        for day in ordered_days:
            prices = prices_as_of(conn, day)
            classes = classifications_as_of(conn, day)
            for trade in trades_by_day.get(day, []):
                sequence += 1
                outcome = _execute_for_scenario(
                    scenario, state, trade, prices, classes, request.rules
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
            marked, peak = _mark(state, prices, peak, day)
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

    with conn:
        _persist_rule(conn, request.rules)
        initial_state_payload = serialize_state(request.initial_state)
        initial_state_payload["state_verified"] = request.initial_state_verified
        conn.execute(
            "INSERT INTO replay_runs(run_id, account_id, date_from, date_to, rule_id, "
            "input_sha256, initial_state_json, sample_label, status, started_at, completed_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(run_id) DO UPDATE SET status = excluded.status, "
            "completed_at = excluded.completed_at, error = excluded.error",
            (
                run_id,
                request.account_id,
                request.date_from,
                request.date_to,
                request.rules.rule_id,
                input_sha256,
                json.dumps(initial_state_payload, sort_keys=True),
                request.sample_label,
                run_status,
                _utc_now(),
                _utc_now(),
            ),
        )
        for scenario, result in scenario_results.items():
            for event in result.events:
                conn.execute(
                    "INSERT INTO replay_events(run_id, scenario, sequence_no, trade_id, "
                    "decision, executed_quantity, reason_code, detail) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(run_id, scenario, sequence_no) DO NOTHING",
                    (
                        run_id,
                        scenario,
                        event.sequence_no,
                        event.trade_id,
                        event.decision,
                        str(event.executed_quantity),
                        event.reason_code,
                        event.detail,
                    ),
                )
            for item in result.daily:
                conn.execute(
                    "INSERT INTO daily_portfolios(run_id, scenario, trade_date, cash, debt, "
                    "market_value, net_asset, drawdown, complete, missing_data_json) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(run_id, scenario, trade_date) DO NOTHING",
                    (
                        run_id,
                        scenario,
                        item.trade_date,
                        str(item.cash),
                        str(item.debt),
                        str(item.market_value),
                        str(item.net_asset),
                        None if item.drawdown is None else str(item.drawdown),
                        int(item.complete),
                        json.dumps(item.missing_symbols),
                    ),
                )
    return ReplayResult(
        run_id=run_id,
        input_sha256=input_sha256,
        rule_id=request.rules.rule_id,
        status=run_status,
        actual_fidelity_complete=actual_fidelity_complete,
        scenarios=scenario_results,
    )
