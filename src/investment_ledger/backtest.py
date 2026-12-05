from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, ROUND_DOWN
from pathlib import Path
from typing import Mapping, Sequence

from .app.calendar import decision_cutoff
from .risk import Rules


STRATEGY_ARMS = ("B0", "B1", "B2", "B3", "B4", "FULL")
LOT_SIZE = Decimal("100")
ZERO = Decimal("0")
ONE = Decimal("1")


@dataclass(frozen=True)
class BacktestBar:
    """A date-only known_at denotes the 15:00 Asia/Shanghai close on that date.

    Timestamped availability must carry an explicit UTC offset or Z.
    """
    symbol: str
    trade_date: str
    open: Decimal | None
    high: Decimal
    low: Decimal
    close: Decimal
    previous_close: Decimal | None
    volume: Decimal | None
    known_at: str | None = None
    source: str = "unknown"


@dataclass(frozen=True)
class ClassificationObservation:
    symbol: str
    valid_from: str
    valid_to: str | None
    stock_type: str | None
    industry: str | None
    industry_chain: str | None
    profit_driver: str | None
    known_at: str | None
    verified: bool
    source: str

    @property
    def complete(self) -> bool:
        return self.verified and all(
            value not in (None, "")
            for value in (
                self.stock_type,
                self.industry,
                self.industry_chain,
                self.profit_driver,
                self.source,
            )
        )


@dataclass(frozen=True)
class ValuationObservation:
    symbol: str
    as_of: str
    known_at: str | None
    pe: Decimal | None
    forward_growth: Decimal | None
    dividend_yield: Decimal | None
    source: str


@dataclass(frozen=True)
class MacroObservation:
    as_of: str
    known_at: str | None
    regime: str
    source: str


@dataclass(frozen=True)
class BacktestCostModel:
    commission_rate: Decimal = Decimal("0.0003")
    minimum_commission: Decimal = Decimal("5")
    stamp_duty_rate: Decimal = Decimal("0.0005")
    slippage_bps: Decimal = Decimal("5")
    main_board_limit_pct: Decimal = Decimal("0.10")
    growth_board_limit_pct: Decimal = Decimal("0.20")
    beijing_limit_pct: Decimal = Decimal("0.30")


@dataclass(frozen=True)
class BacktestRequest:
    bars: tuple[BacktestBar, ...]
    classifications: tuple[ClassificationObservation, ...] = ()
    valuations: tuple[ValuationObservation, ...] = ()
    macro: tuple[MacroObservation, ...] = ()
    strategies: tuple[str, ...] = STRATEGY_ARMS
    initial_cash: Decimal = Decimal("2000000")
    rules: Rules = field(default_factory=Rules.default)
    costs: BacktestCostModel = field(default_factory=BacktestCostModel)
    rebalance_every: int = 2
    survivorship_checked: bool = False

    def __post_init__(self) -> None:
        if not self.bars:
            raise ValueError("bars must not be empty")
        if self.initial_cash <= ZERO:
            raise ValueError("initial_cash must be positive")
        if self.rebalance_every <= 0:
            raise ValueError("rebalance_every must be positive")
        unknown = set(self.strategies) - set(STRATEGY_ARMS)
        if unknown:
            raise ValueError("unsupported strategies: " + ",".join(sorted(unknown)))

    @property
    def date_from(self) -> str:
        return min(bar.trade_date for bar in self.bars)

    @property
    def date_to(self) -> str:
        return max(bar.trade_date for bar in self.bars)


@dataclass(frozen=True)
class IssueRecord:
    code: str
    severity: str
    module: str
    message: str
    evidence: Mapping[str, object] = field(default_factory=dict)
    status: str = "open"

    def to_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "severity": self.severity,
            "module": self.module,
            "message": self.message,
            "evidence": _json_value(dict(self.evidence)),
            "status": self.status,
        }


@dataclass(frozen=True)
class ReadinessResult:
    ready: bool
    issues: tuple[IssueRecord, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "ready": self.ready,
            "issues": [issue.to_dict() for issue in self.issues],
        }


@dataclass(frozen=True)
class BacktestTrade:
    signal_date: str
    execution_date: str
    fill_date: str
    symbol: str
    action: str
    requested_quantity: Decimal
    filled_quantity: Decimal
    fill_price: Decimal | None
    gross_amount: Decimal
    commission: Decimal
    stamp_duty: Decimal
    slippage: Decimal
    reason_codes: tuple[str, ...]

    @property
    def costs(self) -> Decimal:
        return self.commission + self.stamp_duty + self.slippage


@dataclass(frozen=True)
class BacktestDaily:
    trade_date: str
    cash: Decimal
    positions_value: Decimal
    nav: Decimal
    return_pct: Decimal | None
    drawdown: Decimal


@dataclass(frozen=True)
class StrategyResult:
    name: str
    status: str
    metrics: Mapping[str, Decimal]
    trades: tuple[BacktestTrade, ...]
    daily: tuple[BacktestDaily, ...]
    issues: tuple[IssueRecord, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "status": self.status,
            "metrics": _json_value(dict(self.metrics)),
            "trades": [_json_value(trade.__dict__) for trade in self.trades],
            "daily": [_json_value(day.__dict__) for day in self.daily],
            "issues": [issue.to_dict() for issue in self.issues],
        }


@dataclass(frozen=True)
class BacktestResult:
    run_id: str
    manifest_sha256: str
    status: str
    readiness: ReadinessResult
    strategies: Mapping[str, StrategyResult]
    issues: tuple[IssueRecord, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "run_id": self.run_id,
            "manifest_sha256": self.manifest_sha256,
            "status": self.status,
            "readiness": self.readiness.to_dict(),
            "issues": [issue.to_dict() for issue in self.issues],
            "strategies": {
                name: result.to_dict()
                for name, result in sorted(self.strategies.items())
            },
        }


@dataclass(frozen=True)
class LedgerAudit:
    path: str
    schema_version: str | None
    counts: Mapping[str, int]
    issues: tuple[IssueRecord, ...]

    @property
    def ready_for_full_backtest(self) -> bool:
        return not any(issue.severity == "blocker" for issue in self.issues)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "counts": dict(self.counts),
            "ready_for_full_backtest": self.ready_for_full_backtest,
            "issues": [issue.to_dict() for issue in self.issues],
        }


def _json_value(value: object) -> object:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    return value


def _issue(
    code: str,
    module: str,
    message: str,
    evidence: Mapping[str, object] | None = None,
    severity: str = "blocker",
) -> IssueRecord:
    return IssueRecord(
        code=code,
        severity=severity,
        module=module,
        message=message,
        evidence={} if evidence is None else dict(evidence),
    )


def _known_by(value: str | None, as_of: str) -> bool:
    """Compare availability to the signal close, inclusive.

    A legacy date denotes that day's 15:00 Asia/Shanghai close. A timestamp
    must specify its offset so the comparison uses the same instant everywhere.
    """
    if value is None:
        return False
    try:
        cutoff = decision_cutoff(date.fromisoformat(as_of))
        if len(value) == 10:
            known = decision_cutoff(date.fromisoformat(value))
        else:
            known = datetime.fromisoformat(value)
        return known.tzinfo is not None and known <= cutoff
    except ValueError:
        return False


def _valid_on(observation: ClassificationObservation, as_of: str) -> bool:
    return (
        observation.valid_from <= as_of
        and (observation.valid_to is None or observation.valid_to >= as_of)
        and _known_by(observation.known_at, as_of)
    )


def _classification_at(
    classifications: Sequence[ClassificationObservation], symbol: str, as_of: str
) -> ClassificationObservation | None:
    matches = [
        item
        for item in classifications
        if item.symbol == symbol and _valid_on(item, as_of)
    ]
    return max(matches, key=lambda item: item.valid_from) if matches else None


def _valuation_at(
    valuations: Sequence[ValuationObservation], symbol: str, as_of: str
) -> ValuationObservation | None:
    matches = [
        item
        for item in valuations
        if item.symbol == symbol
        and item.as_of <= as_of
        and _known_by(item.known_at, as_of)
    ]
    return max(matches, key=lambda item: item.as_of) if matches else None


def _macro_at(
    observations: Sequence[MacroObservation], as_of: str
) -> MacroObservation | None:
    matches = [
        item
        for item in observations
        if item.as_of <= as_of and _known_by(item.known_at, as_of)
    ]
    return max(matches, key=lambda item: item.as_of) if matches else None


def validate_rules(rules: Rules) -> tuple[IssueRecord, ...]:
    issues: list[IssueRecord] = []
    if rules.profit_driver_active_limit > rules.profit_driver_absolute_limit:
        issues.append(
            _issue(
                "RULE_CONFIG_CONFLICT",
                "rules",
                "normal profit-driver cap exceeds absolute cap",
                {
                    "active_limit": str(rules.profit_driver_active_limit),
                    "absolute_limit": str(rules.profit_driver_absolute_limit),
                },
            )
        )
    if rules.profit_driver_active_limit > Decimal("0.30"):
        issues.append(
            _issue(
                "RULE_CONFIG_CONFLICT",
                "rules",
                "normal profit-driver cap exceeds the framework 30% contract",
                {"active_limit": str(rules.profit_driver_active_limit)},
            )
        )
    if rules.profit_driver_absolute_limit > Decimal("0.35"):
        issues.append(
            _issue(
                "RULE_CONFIG_CONFLICT",
                "rules",
                "absolute profit-driver cap exceeds the framework 35% contract",
                {"absolute_limit": str(rules.profit_driver_absolute_limit)},
            )
        )
    if rules.cash_red_min > rules.cash_target_min:
        issues.append(
            _issue(
                "RULE_CONFIG_CONFLICT",
                "rules",
                "red cash floor exceeds target cash floor",
                {
                    "cash_red_min": str(rules.cash_red_min),
                    "cash_target_min": str(rules.cash_target_min),
                },
            )
        )
    return tuple(issues)


def audit_inputs(request: BacktestRequest) -> ReadinessResult:
    issues: list[IssueRecord] = list(validate_rules(request.rules))
    symbols = sorted({bar.symbol for bar in request.bars})
    days = sorted({bar.trade_date for bar in request.bars})
    needs_classification = any(strategy != "B0" for strategy in request.strategies)
    needs_valuation = any(strategy in {"B3", "B4", "FULL"} for strategy in request.strategies)
    needs_macro = any(strategy in {"B4", "FULL"} for strategy in request.strategies)

    if needs_classification:
        missing_classification = [
            (symbol, day)
            for symbol in symbols
            for day in days
            if any(bar.symbol == symbol and bar.trade_date == day for bar in request.bars)
            and (
                (classification := _classification_at(request.classifications, symbol, day)) is None
                or not classification.complete
            )
        ]
        if not request.classifications or missing_classification:
            issues.append(
                _issue(
                    "DATA_NO_CLASSIFICATION_HISTORY",
                    "point_in_time",
                    "historical classification is missing for one or more symbol-days",
                    {"symbols": len(symbols), "missing_symbol_days": len(missing_classification)},
                )
            )
        if not request.classifications:
            issues.append(
                _issue(
                    "DATA_NO_POINT_IN_TIME",
                    "point_in_time",
                    "classification history is absent, so historical availability cannot be proven",
                    {"dataset": "classifications"},
                )
            )
        if any(item.known_at is None for item in request.classifications):
            issues.append(
                _issue(
                    "DATA_NO_POINT_IN_TIME",
                    "point_in_time",
                    "classification observations do not have known_at",
                    {"dataset": "classifications"},
                )
            )

    if needs_valuation:
        missing_valuation = [
            (symbol, day)
            for symbol in symbols
            for day in days
            if _valuation_at(request.valuations, symbol, day) is None
        ]
        if not request.valuations or missing_valuation:
            issues.append(
                _issue(
                    "DATA_NO_VALUATION_HISTORY",
                    "point_in_time",
                    "historical valuation is missing for one or more symbol-days",
                    {"missing_symbol_days": len(missing_valuation)},
                )
            )
        if not request.valuations:
            issues.append(
                _issue(
                    "DATA_NO_POINT_IN_TIME",
                    "point_in_time",
                    "valuation history is absent, so historical availability cannot be proven",
                    {"dataset": "valuations"},
                )
            )
        if any(item.known_at is None for item in request.valuations):
            issues.append(
                _issue(
                    "DATA_NO_POINT_IN_TIME",
                    "point_in_time",
                    "valuation observations do not have known_at",
                    {"dataset": "valuations"},
                )
            )

    if needs_macro:
        if any(_macro_at(request.macro, day) is None for day in days):
            issues.append(
                _issue(
                    "DATA_NO_MACRO_HISTORY",
                    "point_in_time",
                    "historical macro state is missing for the requested dates",
                    {"days": len(days)},
                )
            )
        if not request.macro:
            issues.append(
                _issue(
                    "DATA_NO_POINT_IN_TIME",
                    "point_in_time",
                    "macro history is absent, so historical availability cannot be proven",
                    {"dataset": "macro"},
                )
            )
        if any(item.known_at is None for item in request.macro):
            issues.append(
                _issue(
                    "DATA_NO_POINT_IN_TIME",
                    "point_in_time",
                    "macro observations do not have known_at",
                    {"dataset": "macro"},
                )
            )

    if not request.survivorship_checked:
        issues.append(
            _issue(
                "DATA_SURVIVORSHIP_BIAS",
                "universe",
                "the historical universe has not been checked for delisted and suspended names",
            )
        )

    execution_bars = [bar for bar in request.bars if bar.trade_date != request.date_from]
    if any(bar.open is None for bar in execution_bars):
        issues.append(
            _issue(
                "EXECUTION_ASSUMPTION_UNVERIFIED",
                "execution",
                "one or more next-session open prices are missing",
                {"dataset": "bars"},
            )
        )
    unavailable_prices = sum(not _known_by(bar.known_at, bar.trade_date) for bar in request.bars)
    if unavailable_prices:
        issues.append(
            _issue(
                "DATA_NO_POINT_IN_TIME",
                "point_in_time",
                "price availability cannot be established by the session close",
                {"dataset": "prices", "unavailable_bars": unavailable_prices},
            )
        )

    # Preserve one stable issue per code/dataset while keeping evidence compact.
    unique: dict[tuple[str, str, object], IssueRecord] = {}
    for issue in issues:
        unique.setdefault((issue.code, issue.module, issue.evidence.get("dataset")), issue)
    final = tuple(unique.values())
    return ReadinessResult(
        ready=not any(issue.severity == "blocker" for issue in final),
        issues=final,
    )


@dataclass
class _Position:
    lots: list[tuple[str, Decimal]]

    @property
    def quantity(self) -> Decimal:
        return sum((quantity for _, quantity in self.lots), ZERO)

    def sellable_quantity(self, trade_date: str) -> Decimal:
        return sum(
            (quantity for acquired, quantity in self.lots if acquired < trade_date),
            ZERO,
        )

    def add(self, trade_date: str, quantity: Decimal) -> None:
        self.lots.append((trade_date, quantity))

    def remove(self, quantity: Decimal) -> Decimal:
        remaining = quantity
        removed = ZERO
        new_lots: list[tuple[str, Decimal]] = []
        for acquired, lot_quantity in self.lots:
            if remaining <= ZERO:
                new_lots.append((acquired, lot_quantity))
                continue
            take = min(lot_quantity, remaining)
            remaining -= take
            removed += take
            left = lot_quantity - take
            if left > ZERO:
                new_lots.append((acquired, left))
        self.lots = new_lots
        return removed


def _board_limit(symbol: str, costs: BacktestCostModel) -> Decimal:
    if symbol.startswith(("300", "301", "688")):
        return costs.growth_board_limit_pct
    if symbol.startswith(("4", "8")):
        return costs.beijing_limit_pct
    return costs.main_board_limit_pct


def _locked_reason(symbol: str, bar: BacktestBar, action: str, costs: BacktestCostModel) -> str | None:
    if bar.open is None or bar.previous_close is None or bar.previous_close <= ZERO:
        return None
    if not (bar.open == bar.high == bar.low == bar.close):
        return None
    move = (bar.open - bar.previous_close) / bar.previous_close
    limit = _board_limit(symbol, costs)
    if action == "buy" and move >= limit:
        return "limit_up_locked"
    if action == "sell" and -move >= limit:
        return "limit_down_locked"
    return None


def _fill_price(open_price: Decimal, action: str, costs: BacktestCostModel) -> Decimal:
    slip = costs.slippage_bps / Decimal("10000")
    return open_price * (ONE + slip if action == "buy" else ONE - slip)


def _commission(gross: Decimal, costs: BacktestCostModel) -> Decimal:
    return max(gross * costs.commission_rate, costs.minimum_commission) if gross > ZERO else ZERO


def _trade_costs(quantity: Decimal, fill_price: Decimal, action: str, costs: BacktestCostModel) -> tuple[Decimal, Decimal, Decimal]:
    gross = quantity * fill_price
    commission = _commission(gross, costs)
    stamp = gross * costs.stamp_duty_rate if action == "sell" else ZERO
    slippage = quantity * fill_price * costs.slippage_bps / Decimal("10000")
    return gross, commission, stamp + slippage


def _floor_lot(quantity: Decimal) -> Decimal:
    return (quantity // LOT_SIZE) * LOT_SIZE


def _group_value(
    positions: Mapping[str, _Position],
    prices: Mapping[str, Decimal],
    classifications: Sequence[ClassificationObservation],
    as_of: str,
    attribute: str,
) -> dict[str, Decimal]:
    result: dict[str, Decimal] = {}
    for symbol, position in positions.items():
        classification = _classification_at(classifications, symbol, as_of)
        group = None if classification is None else getattr(classification, attribute)
        if group:
            result[group] = result.get(group, ZERO) + position.quantity * prices[symbol]
    return result


def _target_symbols(
    strategy: str,
    as_of: str,
    day_bars: Mapping[str, BacktestBar],
    request: BacktestRequest,
) -> tuple[str, ...]:
    if strategy == "B0":
        return ()
    candidates: list[str] = []
    for symbol, bar in sorted(day_bars.items()):
        previous = bar.previous_close
        positive_trend = previous is not None and bar.close > previous
        if strategy == "B1":
            candidates.append(symbol)
        elif strategy in {"B2", "B3", "B4", "FULL"} and positive_trend:
            candidates.append(symbol)
    if strategy in {"B3", "B4", "FULL"}:
        candidates = [
            symbol
            for symbol in candidates
            if (
                (valuation := _valuation_at(request.valuations, symbol, as_of)) is not None
                and valuation.pe is not None
                and valuation.forward_growth is not None
                and valuation.forward_growth > ZERO
                and valuation.pe / (valuation.forward_growth * Decimal("100")) <= ONE
            )
        ]
    if strategy in {"B4", "FULL"}:
        macro = _macro_at(request.macro, as_of)
        if macro is None or macro.regime.casefold() in {"risk_off", "red", "tight"}:
            return ()
    if strategy == "FULL":
        candidates = [
            symbol
            for symbol in candidates
            if (classification := _classification_at(request.classifications, symbol, as_of))
            is not None
            and classification.complete
        ]
    return tuple(candidates)


def _target_weights(
    strategy: str,
    as_of: str,
    day_bars: Mapping[str, BacktestBar],
    request: BacktestRequest,
) -> dict[str, Decimal]:
    symbols = _target_symbols(strategy, as_of, day_bars, request)
    if not symbols:
        return {}
    equal = ONE / Decimal(len(symbols))
    return {
        symbol: min(equal, request.rules.single_stock_active_limit)
        for symbol in symbols
    }


def _buy_affordable(
    desired: Decimal,
    fill_price: Decimal,
    cash: Decimal,
    reserve: Decimal,
    costs: BacktestCostModel,
) -> Decimal:
    quantity = _floor_lot(desired)
    while quantity > ZERO:
        gross = quantity * fill_price
        total = gross + _commission(gross, costs)
        if cash - total >= reserve:
            return quantity
        quantity -= LOT_SIZE
    return ZERO


def _capacity_quantity(
    symbol: str,
    positions: Mapping[str, _Position],
    open_prices: Mapping[str, Decimal],
    classifications: Sequence[ClassificationObservation],
    as_of: str,
    nav: Decimal,
    rules: Rules,
) -> Decimal:
    classification = _classification_at(classifications, symbol, as_of)
    if classification is None or nav <= ZERO:
        return ZERO
    caps = (
        ("industry", rules.industry_active_limit),
        ("industry_chain", rules.industry_chain_active_limit),
        ("profit_driver", rules.profit_driver_active_limit),
    )
    allowed_value = nav * rules.single_stock_active_limit
    for attribute, cap in caps:
        group = getattr(classification, attribute)
        existing = _group_value(positions, open_prices, classifications, as_of, attribute).get(group, ZERO)
        allowed_value = min(allowed_value, max(ZERO, nav * cap - existing))
    return _floor_lot(allowed_value / open_prices[symbol])


def _execute_rebalance(
    signal_date: str,
    execution_date: str,
    targets: Mapping[str, Decimal],
    cash: Decimal,
    positions: dict[str, _Position],
    bars: Mapping[str, BacktestBar],
    request: BacktestRequest,
) -> tuple[Decimal, list[BacktestTrade]]:
    open_prices = {symbol: bar.open for symbol, bar in bars.items() if bar.open is not None}
    nav_open = cash + sum(
        (position.quantity * open_prices[symbol] for symbol, position in positions.items()),
        ZERO,
    )
    trades: list[BacktestTrade] = []
    desired_values = {
        symbol: weight * nav_open
        for symbol, weight in targets.items()
        if symbol in bars and bars[symbol].open is not None
    }
    symbols = sorted(set(positions) | set(desired_values))

    # Sell first, so a rebalance can reuse released cash without hiding liquidity risk.
    for symbol in symbols:
        if symbol not in positions or symbol not in bars or bars[symbol].open is None:
            continue
        position = positions[symbol]
        bar = bars[symbol]
        price = bar.open
        target_qty = _floor_lot(desired_values.get(symbol, ZERO) / price)
        request_qty = max(ZERO, position.quantity - target_qty)
        if request_qty <= ZERO:
            continue
        reasons: list[str] = []
        locked = _locked_reason(symbol, bar, "sell", request.costs)
        if locked:
            reasons.append(locked)
        sellable = position.sellable_quantity(execution_date)
        if sellable < request_qty:
            reasons.append("t1_sell_blocked")
        if reasons:
            trades.append(
                BacktestTrade(
                    signal_date, execution_date, execution_date, symbol, "sell",
                    request_qty, ZERO, None, ZERO, ZERO, ZERO, ZERO, tuple(sorted(set(reasons))),
                )
            )
            continue
        quantity = min(request_qty, sellable)
        fill = _fill_price(price, "sell", request.costs)
        gross, commission, stamp_and_slippage = _trade_costs(quantity, fill, "sell", request.costs)
        stamp = gross * request.costs.stamp_duty_rate
        slippage = stamp_and_slippage - stamp
        position.remove(quantity)
        if position.quantity <= ZERO:
            del positions[symbol]
        cash += gross - commission - stamp
        trades.append(
            BacktestTrade(
                signal_date, execution_date, execution_date, symbol, "sell",
                request_qty, quantity, fill, gross, commission, stamp, slippage, (),
            )
        )

    for symbol in symbols:
        if symbol not in bars or bars[symbol].open is None:
            continue
        bar = bars[symbol]
        price = bar.open
        current = positions.get(symbol).quantity if symbol in positions else ZERO
        target_qty = _floor_lot(desired_values.get(symbol, ZERO) / price)
        request_qty = max(ZERO, target_qty - current)
        if request_qty <= ZERO:
            continue
        reasons: list[str] = []
        locked = _locked_reason(symbol, bar, "buy", request.costs)
        if locked:
            reasons.append(locked)
        fill = _fill_price(price, "buy", request.costs)
        capacity = _capacity_quantity(
            symbol, positions, open_prices, request.classifications,
            signal_date, nav_open, request.rules,
        )
        quantity = min(request_qty, capacity)
        reserve = nav_open * request.rules.cash_target_min
        quantity = _buy_affordable(quantity, fill, cash, reserve, request.costs)
        if reasons or quantity <= ZERO:
            if quantity <= ZERO and not reasons:
                reasons.append("cash_or_capacity_blocked")
            trades.append(
                BacktestTrade(
                    signal_date, execution_date, execution_date, symbol, "buy",
                    request_qty, ZERO, None, ZERO, ZERO, ZERO, ZERO, tuple(sorted(set(reasons))),
                )
            )
            continue
        gross, commission, stamp_and_slippage = _trade_costs(quantity, fill, "buy", request.costs)
        slippage = stamp_and_slippage
        total = gross + commission
        if symbol not in positions:
            positions[symbol] = _Position([])
        positions[symbol].add(execution_date, quantity)
        cash -= total
        trades.append(
            BacktestTrade(
                signal_date, execution_date, execution_date, symbol, "buy",
                request_qty, quantity, fill, gross, commission, ZERO, slippage, (),
            )
        )

    return cash, trades


def _metrics(daily: Sequence[BacktestDaily], trades: Sequence[BacktestTrade], violations: int) -> dict[str, Decimal]:
    if not daily:
        return {"trade_count": ZERO, "rule_violations": Decimal(violations)}
    initial = daily[0].nav
    final = daily[-1].nav
    total_return = final / initial - ONE if initial else ZERO
    periods = max(1, len(daily) - 1)
    annualized = Decimal(str((float(final / initial) ** (252 / periods)) - 1)) if initial and final > ZERO else Decimal("-1")
    drawdown = min((day.drawdown for day in daily), default=ZERO)
    positive = [day.return_pct for day in daily[1:] if day.return_pct is not None]
    mean = sum(positive, ZERO) / Decimal(len(positive)) if positive else ZERO
    variance = sum(((item - mean) ** 2 for item in positive), ZERO) / Decimal(len(positive)) if positive else ZERO
    std = Decimal(str(math.sqrt(float(variance)))) if variance > ZERO else ZERO
    sharpe = mean / std * Decimal(str(math.sqrt(252))) if std > ZERO else ZERO
    downside = [min(item, ZERO) for item in positive]
    downside_var = sum((item ** 2 for item in downside), ZERO) / Decimal(len(downside)) if downside else ZERO
    downside_dev = Decimal(str(math.sqrt(float(downside_var)))) if downside_var > ZERO else ZERO
    sortino = mean / downside_dev * Decimal(str(math.sqrt(252))) if downside_dev > ZERO else ZERO
    gross = sum((trade.gross_amount for trade in trades), ZERO)
    costs = sum((trade.commission + trade.stamp_duty + trade.slippage for trade in trades), ZERO)
    exits = sum(
        1
        for trade in trades
        if trade.action == "sell" and trade.filled_quantity > ZERO
    )
    return {
        "initial_nav": initial,
        "final_nav": final,
        "total_return": total_return,
        "annualized_return": annualized,
        "max_drawdown": drawdown,
        "calmar": annualized / abs(drawdown) if drawdown < ZERO else ZERO,
        "sharpe": sharpe,
        "sortino": sortino,
        "turnover": gross / initial if initial else ZERO,
        "costs": costs,
        "cost_ratio": costs / gross if gross else ZERO,
        "trade_count": Decimal(len(trades)),
        "filled_trade_count": Decimal(sum(trade.filled_quantity > ZERO for trade in trades)),
        "exit_trade_count": Decimal(exits),
        "rule_violations": Decimal(violations),
    }


def _daily_hard_limit_breaches(
    strategy: str,
    day: BacktestDaily,
    driver_values: Mapping[str, Decimal],
    rules: Rules,
) -> list[IssueRecord]:
    """Record each breached account limit or profit-driver group once per close."""
    breaches: list[IssueRecord] = []

    def record(rule: str, actual: Decimal, limit: Decimal, group: str | None = None) -> None:
        evidence = dict(strategy=strategy, trade_date=day.trade_date, rule=rule,
                        actual=actual, limit=limit)
        if group is not None:
            evidence["group"] = group
        subject = rule if group is None else f"{rule} ({group})"
        breaches.append(_issue(
            "RULE_VIOLATION", "risk",
            f"{strategy} {day.trade_date} {subject}: {actual} (limit {limit})",
            evidence, severity="warning",
        ))

    if day.nav <= ZERO:
        record("nonpositive_nav", day.nav, ZERO)
        return breaches
    cash_ratio = day.cash / day.nav
    if cash_ratio < rules.cash_red_min:
        record("cash_red_min", cash_ratio, rules.cash_red_min)
    stock_ratio = day.positions_value / day.nav
    if stock_ratio > rules.stock_to_nav_red_max:
        record("stock_to_nav_red_max", stock_ratio, rules.stock_to_nav_red_max)
    for group, value in driver_values.items():
        weight = value / day.nav
        if weight > rules.profit_driver_absolute_limit:
            record("profit_driver_absolute_limit", weight, rules.profit_driver_absolute_limit, group)
    return breaches


def _run_strategy(strategy: str, request: BacktestRequest) -> StrategyResult:
    dates = sorted({bar.trade_date for bar in request.bars})
    by_day: dict[str, dict[str, BacktestBar]] = {}
    for bar in request.bars:
        by_day.setdefault(bar.trade_date, {})[bar.symbol] = bar
    cash = request.initial_cash
    positions: dict[str, _Position] = {}
    daily: list[BacktestDaily] = []
    trades: list[BacktestTrade] = []
    peak: Decimal | None = None
    previous_nav: Decimal | None = None
    breaches: list[IssueRecord] = []

    for index, trade_date in enumerate(dates):
        day_bars = by_day[trade_date]
        missing = sorted(positions.keys() - day_bars.keys())
        if missing:
            issue = _issue(
                "DATA_MISSING_HELD_BAR", "prices",
                f"{strategy} {trade_date} missing bar for held symbol(s) {', '.join(missing)}",
                {"strategy": strategy, "trade_date": trade_date, "symbols": missing},
            )
            return StrategyResult(strategy, "blocked", {}, tuple(trades), tuple(daily), (*breaches, issue))
        if index > 0 and (index - 1) % request.rebalance_every == 0:
            signal_date = dates[index - 1]
            targets = _target_weights(strategy, signal_date, by_day[signal_date], request)
            cash, executed = _execute_rebalance(
                signal_date, trade_date, targets, cash, positions,
                day_bars, request,
            )
            trades.extend(executed)
        close_prices = {symbol: day_bars[symbol].close for symbol in positions}
        positions_value = sum((pos.quantity * close_prices[s] for s, pos in positions.items()), ZERO)
        nav = cash + positions_value
        peak = nav if peak is None else max(peak, nav)
        drawdown = nav / peak - ONE if peak else ZERO
        return_pct = None if previous_nav is None or previous_nav == ZERO else nav / previous_nav - ONE
        day = BacktestDaily(trade_date, cash, positions_value, nav, return_pct, drawdown)
        daily.append(day)
        driver_values = _group_value(positions, close_prices, request.classifications, trade_date, "profit_driver")
        breaches.extend(_daily_hard_limit_breaches(strategy, day, driver_values, request.rules))
        previous_nav = nav

    return StrategyResult(
        name=strategy,
        status="success",
        metrics=_metrics(daily, trades, len(breaches)),
        trades=tuple(trades),
        daily=tuple(daily),
        issues=tuple(breaches),
    )


def _manifest(request: BacktestRequest) -> dict[str, object]:
    return {
        "date_from": request.date_from,
        "date_to": request.date_to,
        "strategies": list(request.strategies),
        "initial_cash": str(request.initial_cash),
        "rules": request.rules.to_dict(),
        "costs": _json_value(request.costs.__dict__),
        "rebalance_every": request.rebalance_every,
        "survivorship_checked": request.survivorship_checked,
        "bars": [_json_value(bar.__dict__) for bar in sorted(request.bars, key=lambda item: (item.trade_date, item.symbol))],
        "classifications": [_json_value(item.__dict__) for item in sorted(request.classifications, key=lambda item: (item.symbol, item.valid_from))],
        "valuations": [_json_value(item.__dict__) for item in sorted(request.valuations, key=lambda item: (item.symbol, item.as_of))],
        "macro": [_json_value(item.__dict__) for item in sorted(request.macro, key=lambda item: item.as_of)],
    }


def _hash_payload(payload: object) -> str:
    encoded = json.dumps(_json_value(payload), ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def run_backtest(request: BacktestRequest) -> BacktestResult:
    readiness = audit_inputs(request)
    manifest_sha256 = _hash_payload(_manifest(request))
    run_id = "bt-" + manifest_sha256[:16]
    if not readiness.ready:
        return BacktestResult(
            run_id=run_id,
            manifest_sha256=manifest_sha256,
            status="blocked",
            readiness=readiness,
            strategies={},
            issues=readiness.issues,
        )
    strategies = {
        strategy: _run_strategy(strategy, request)
        for strategy in request.strategies
    }
    strategy_issues = tuple(issue for arm in strategies.values() for issue in arm.issues)
    return BacktestResult(
        run_id=run_id,
        manifest_sha256=manifest_sha256,
        status="blocked" if any(arm.status == "blocked" for arm in strategies.values()) else "success",
        readiness=readiness,
        strategies=strategies,
        issues=readiness.issues + strategy_issues,
    )


def _synthetic_bars() -> tuple[BacktestBar, ...]:
    dates = ("2026-01-02", "2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08", "2026-01-09")
    series = {
        "000001": (10, 10.5, 11, 11.5, 12, 12.5),
        "600001": (20, 19.8, 20.2, 20.0, 20.4, 20.1),
    }
    bars: list[BacktestBar] = []
    for symbol, values in series.items():
        previous: Decimal | None = None
        for trade_date, raw in zip(dates, values):
            price = Decimal(str(raw))
            if previous is None:
                previous = price - Decimal("0.5")
            bars.append(BacktestBar(symbol, trade_date, price, price, price, price, previous, Decimal("100000"), trade_date, "synthetic"))
            previous = price
    return tuple(bars)


def synthetic_request() -> BacktestRequest:
    return BacktestRequest(
        bars=_synthetic_bars(),
        classifications=tuple(
            ClassificationObservation(
                symbol=symbol,
                valid_from="2026-01-01",
                valid_to=None,
                stock_type="growth" if symbol == "000001" else "value",
                industry="industry-a" if symbol == "000001" else "industry-b",
                industry_chain="chain-a" if symbol == "000001" else "chain-b",
                profit_driver="driver-a" if symbol == "000001" else "driver-b",
                known_at="2026-01-01",
                verified=True,
                source="synthetic",
            )
            for symbol in ("000001", "600001")
        ),
        valuations=tuple(
            ValuationObservation(
                symbol=symbol,
                as_of="2026-01-01",
                known_at="2026-01-01",
                pe=Decimal("20") if symbol == "000001" else Decimal("12"),
                forward_growth=Decimal("0.30") if symbol == "000001" else Decimal("0.08"),
                dividend_yield=None,
                source="synthetic",
            )
            for symbol in ("000001", "600001")
        ),
        macro=(MacroObservation("2026-01-01", "2026-01-01", "neutral", "synthetic"),),
        survivorship_checked=True,
    )


def write_backtest_reports(result: BacktestResult, out_dir: Path | str) -> tuple[Path, Path]:
    out = Path(out_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "backtest.json"
    markdown_path = out / "backtest.md"
    json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    lines = [
        "# 投资体系框架回测",
        "",
        f"- 运行 ID：`{result.run_id}`",
        f"- 清单哈希：`{result.manifest_sha256}`",
        f"- 状态：`{result.status}`",
        f"- 点时数据就绪：`{str(result.readiness.ready).lower()}`",
        "",
        "## 问题",
        "",
    ]
    if result.issues:
        lines.extend(f"- `{issue.code}` [{issue.severity}] {issue.message}" for issue in result.issues)
    else:
        lines.append("- 无")
    lines.extend(["", "## 策略臂", "", "| 策略 | 状态 | 总收益 | 最大回撤 | 换手 | 成本 | 违规 |", "|---|---|---:|---:|---:|---:|---:|"])
    for name, strategy in sorted(result.strategies.items()):
        metrics = strategy.metrics
        lines.append(
            f"| {name} | {strategy.status} | {metrics.get('total_return', '—')} | "
            f"{metrics.get('max_drawdown', '—')} | {metrics.get('turnover', '—')} | "
            f"{metrics.get('costs', '—')} | {metrics.get('rule_violations', '—')} |"
        )
    lines.extend(["", "该报告只验证实现和数据边界，不构成收益承诺；缺少点时数据时不得将结果解释为真实市场体系有效。", ""])
    markdown_path.write_text("\n".join(lines), encoding="utf-8")
    return json_path, markdown_path


def audit_input_files(
    base_db: Path | str,
    holdings_path: Path | str,
    holdings_as_of: str,
    statement_paths: Sequence[Path | str],
) -> dict[str, object]:
    """Import broker exports into a temporary database copy and audit readiness.

    This deliberately never mutates ``base_db``. The output is aggregate and omits
    source paths, account identifiers, symbols, balances, and raw rows.
    """
    from .db import connect, initialize
    from .holdings import import_holdings, load_snapshot_state
    from .statements import import_statement

    source = Path(base_db).expanduser().resolve()
    holdings = Path(holdings_path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(str(source))
    if not holdings.is_file():
        raise FileNotFoundError(str(holdings))
    source_conn = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    try:
        source_row = source_conn.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()
        source_schema_version = None if source_row is None else str(source_row[0])
    finally:
        source_conn.close()
    with tempfile.TemporaryDirectory(prefix="investment-input-audit-") as temp:
        sandbox = Path(temp) / "ledger.sqlite3"
        read_conn = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
        write_conn = sqlite3.connect(sandbox)
        try:
            read_conn.backup(write_conn)
        finally:
            read_conn.close()
            write_conn.close()
        conn = connect(sandbox)
        try:
            initialize(conn)
            holdings_result = import_holdings(
                conn,
                account_id="sandbox-account",
                broker="gf",
                path=holdings,
                as_of_date=holdings_as_of,
            )
            snapshot = load_snapshot_state(conn, "sandbox-account", holdings_as_of)
            statement_results = [
                import_statement(
                    conn,
                    account_id="sandbox-account",
                    broker="gf",
                    path=Path(path).expanduser().resolve(),
                ).to_dict()
                for path in statement_paths
            ]
            conn.commit()
            audit = audit_ledger_database(sandbox)
            return {
                "sandbox_only": True,
                "holdings": {
                    "as_of_date": holdings_result.as_of_date,
                    "positions": holdings_result.imported_positions,
                    "verification_status": holdings_result.verification_status,
                    "reason_codes": list(holdings_result.reason_codes),
                    "state_available": snapshot.state is not None,
                },
                "statements": statement_results,
                "counts": dict(audit.counts),
                "source_schema_version": source_schema_version,
                "sandbox_schema_version": audit.schema_version,
                "ready_for_full_backtest": audit.ready_for_full_backtest,
                "issues": [issue.to_dict() for issue in audit.issues],
            }
        finally:
            conn.close()


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}


def _count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def audit_ledger_database(path: Path | str) -> LedgerAudit:
    resolved = Path(path).expanduser().resolve()
    if not resolved.exists():
        raise FileNotFoundError(str(resolved))
    conn = sqlite3.connect(f"file:{resolved}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        tables = {
            str(row[0])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        schema_version = None
        if "schema_meta" in tables:
            row = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
            schema_version = None if row is None else str(row[0])
        counts = {
            table: _count(conn, table)
            for table in ("trades", "market_prices", "instrument_classifications", "analysis_observations", "analysis_features")
            if table in tables
        }
        issues: list[IssueRecord] = []
        class_count = counts.get("instrument_classifications", 0)
        if class_count == 0:
            issues.append(_issue("DATA_NO_CLASSIFICATION_HISTORY", "private_ledger", "private ledger has no historical classifications", {"rows": class_count}))
        class_columns = _table_columns(conn, "instrument_classifications") if "instrument_classifications" in tables else set()
        if "known_at" not in class_columns and "available_at" not in class_columns:
            issues.append(_issue("DATA_NO_POINT_IN_TIME", "private_ledger", "classification table has no historical availability timestamp", {"dataset": "instrument_classifications"}))
        if not {"valuation_observations", "analysis_valuations"}.intersection(tables):
            issues.append(_issue("DATA_NO_VALUATION_HISTORY", "private_ledger", "private ledger has no historical valuation table"))
        else:
            valuation_tables = {"valuation_observations", "analysis_valuations"}.intersection(tables)
            if sum(_count(conn, table) for table in valuation_tables) == 0:
                issues.append(_issue("DATA_NO_VALUATION_HISTORY", "private_ledger", "historical valuation tables are empty"))
        macro_tables = {"analysis_series", "analysis_observations", "analysis_features"}
        present_macro_tables = macro_tables.intersection(tables)
        if not present_macro_tables or sum(_count(conn, table) for table in present_macro_tables) == 0:
            issues.append(_issue("DATA_NO_MACRO_HISTORY", "private_ledger", "private ledger has no macro history tables"))
        else:
            macro_columns = set().union(*(_table_columns(conn, table) for table in present_macro_tables))
            if "known_at" not in macro_columns and "available_at" not in macro_columns:
                issues.append(_issue("DATA_NO_POINT_IN_TIME", "private_ledger", "macro tables have no historical availability timestamp", {"dataset": "macro"}))
        price_columns = _table_columns(conn, "market_prices") if "market_prices" in tables else set()
        if "known_at" not in price_columns and "available_at" not in price_columns:
            issues.append(_issue("DATA_NO_POINT_IN_TIME", "private_ledger", "price table has no point-in-time availability timestamp", {"dataset": "market_prices"}))
        if "account_snapshots" in tables:
            verified_snapshot = conn.execute(
                "SELECT 1 FROM account_snapshots "
                "WHERE verification_status = 'verified' "
                "AND cash IS NOT NULL AND debt IS NOT NULL AND net_asset IS NOT NULL "
                "LIMIT 1"
            ).fetchone()
            if verified_snapshot is None:
                issues.append(_issue("DATA_NO_VERIFIED_OPENING_STATE", "private_ledger", "no verified cash/debt/net-asset opening snapshot is available"))
        issues.append(_issue("DATA_SURVIVORSHIP_BIAS", "private_ledger", "private ledger does not contain a verified historical universe with delisted names"))
        issues.append(_issue("EXECUTION_ASSUMPTION_UNVERIFIED", "private_ledger", "actual trades can be audited, but counterfactual next-session execution is not evidenced by the ledger"))
        return LedgerAudit(str(resolved), schema_version, counts, tuple(issues))
    finally:
        conn.close()
