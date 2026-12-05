"""Portfolio read models: positions, risk and exposure from the same domain
functions the CLI uses — never a second implementation of the math."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import MappingProxyType
from typing import Mapping, Sequence

from ... import replay
from ...db import account_reference
from ...holdings import load_snapshot_state
from ...models import PortfolioState, Position
from ...operations import rebuild_actual_state
from ..calendar import register_utc_clock, utc_instant
from ...cockpit_history import SHANGHAI, active_rule_id_at, end_of_day, next_midnight
from ...risk import Rules, evaluate_portfolio
from .health import _reference_trading_day


@dataclass(frozen=True)
class PositionRow:
    symbol: str
    name: str
    quantity: Decimal
    average_cost: Decimal | None
    market_price: Decimal | None
    price_date: str | None
    market_value: Decimal | None
    weight: Decimal | None
    price_status: str  # ok | stale | missing
    classification_status: str  # verified | unverified | missing | expired


@dataclass(frozen=True)
class AccountSummary:
    account_ref: str
    display_name: str
    account_type: str
    snapshot_date: str | None
    snapshot_verified: bool
    state_available: bool


@dataclass(frozen=True)
class RiskView:
    status: str  # green | yellow | red
    reason_codes: tuple[str, ...]
    net_asset: Decimal | None
    cash_ratio: Decimal | None
    stock_to_nav: Decimal | None
    single_stock_weights: Mapping[str, Decimal]
    group_weights: Mapping[str, Decimal]
    missing_prices: tuple[str, ...]
    unverified_classifications: tuple[str, ...]
    state_fidelity_complete: bool
    reliable_for_execution: bool


def account_summary(conn: sqlite3.Connection, account_id: str, as_of: date, *, holdings: HoldingsView | None = None) -> AccountSummary | None:
    register_utc_clock(conn)
    row = conn.execute(
        "SELECT account_id, account_type, display_name, account_ref FROM accounts "
        "WHERE account_id = ? AND utc_instant(created_at) < utc_instant(?)",
        (account_id, next_midnight(as_of)),
    ).fetchone()
    if row is None:
        return None
    snapshot = conn.execute(
        "SELECT as_of_date, verification_status FROM account_snapshots "
        "WHERE account_id = ? AND as_of_date <= ? ORDER BY as_of_date DESC LIMIT 1",
        (account_id, as_of.isoformat()),
    ).fetchone()
    holdings = holdings or holdings_at(conn, account_id, as_of)
    return AccountSummary(
        account_ref=row["account_ref"] or account_reference(account_id),
        display_name=row["display_name"] or (row["account_ref"] or account_reference(account_id)),
        account_type=row["account_type"],
        snapshot_date=None if snapshot is None else snapshot["as_of_date"],
        snapshot_verified=snapshot is not None and snapshot["verification_status"] == "verified",
        state_available=holdings.state is not None,
    )


def active_rules(conn: sqlite3.Connection, scope: str = "risk", *, as_of: date | None = None) -> Rules | None:
    as_of = as_of or datetime.now(SHANGHAI).date()
    bound = active_rule_id_at(conn, scope, end_of_day(as_of).isoformat())
    params = [next_midnight(as_of)]
    predicate = ""
    if bound is not None:
        predicate = " AND rule_id = ?"
        params.append(bound)
    row = conn.execute(
        "SELECT rules_json FROM rule_versions WHERE utc_instant(created_at) < utc_instant(?)"
        + predicate + " ORDER BY utc_instant(created_at) DESC, rule_id LIMIT 1", params,
    ).fetchone()
    if row is None:
        return None
    try:
        return Rules.from_payload(json.loads(row["rules_json"]))
    except (ValueError, TypeError):
        return None


@dataclass(frozen=True)
class HoldingsView:
    snapshot_date: str | None
    status: str  # verified, rebuilt, retrospective, snapshot_only, incomplete, missing
    state: PortfolioState | None
    positions: Mapping[str, Position]
    reasons: tuple[str, ...]


def holdings_at(conn: sqlite3.Connection, account_id: str, as_of: date) -> HoldingsView:
    row = conn.execute(
        "SELECT s.as_of_date,b.imported_at FROM account_snapshots s LEFT JOIN import_batches b ON b.batch_id=s.source_batch_id "
        "WHERE s.account_id=? AND s.as_of_date<=? ORDER BY s.as_of_date DESC LIMIT 1",
        (account_id, as_of.isoformat()),
    ).fetchone()
    if row is None:
        return HoldingsView(None, "missing", None, {}, ("snapshot_missing",))
    anchor, imported = row
    received = utc_instant(imported)
    known = received is not None and received <= utc_instant(end_of_day(as_of).isoformat())
    warnings = () if known else ("snapshot_not_known_at_cutoff",)
    loaded = load_snapshot_state(conn, account_id, anchor)
    if loaded.state is None:
        same_day = anchor == as_of.isoformat()
        return HoldingsView(anchor, "snapshot_only" if same_day else "incomplete", None,
                            loaded.positions if same_day else {}, loaded.reason_codes or ("snapshot_unverified",))
    if anchor == as_of.isoformat():
        return HoldingsView(anchor, "verified" if known else "retrospective", loaded.state, loaded.positions, warnings)
    rebuilt = rebuild_actual_state(
        conn, account_id=account_id, date_from=(date.fromisoformat(anchor) + timedelta(days=1)).isoformat(),
        as_of_date=as_of.isoformat(), initial_state=loaded.state, initial_state_verified=loaded.verified,
    )
    if not rebuilt.actual_fidelity_complete:
        return HoldingsView(anchor, "incomplete", None, {}, ("state_replay_incomplete", *rebuilt.missing))
    return HoldingsView(anchor, "rebuilt", rebuilt.state, rebuilt.state.positions, warnings)


def risk_view(
    conn: sqlite3.Connection, account_id: str, as_of: date, rules: Rules | None = None,
    *, holdings: HoldingsView | None = None,
) -> RiskView | None:
    rules = rules if rules is not None else active_rules(conn, as_of=as_of)
    if rules is None:
        return None
    holdings = holdings or holdings_at(conn, account_id, as_of)
    if holdings.state is None:
        if holdings.status != "incomplete":
            return None
        return RiskView(status="yellow", reason_codes=holdings.reasons, net_asset=None, cash_ratio=None,
                        stock_to_nav=None, single_stock_weights={}, group_weights={}, missing_prices=(),
                        unverified_classifications=(), state_fidelity_complete=False, reliable_for_execution=False)
    quotes, class_rows = replay.market_inputs_at(conn, as_of.isoformat(), tuple(holdings.positions), end_of_day(as_of))
    prices = {symbol: Decimal(row["close"]) for symbol, row in quotes.items()}
    classifications = replay.classifications_from_rows(class_rows.values())
    snapshot = evaluate_portfolio(holdings.state, prices, classifications, rules)
    reference_day = _reference_trading_day(conn, as_of).isoformat()
    reasons = [*snapshot.reason_codes, *holdings.reasons]
    # Broker exports contain events, not a declaration that the entire interval was imported.
    # A later reconciled statement is the evidence of complete coverage.
    current_statement = holdings.snapshot_date >= reference_day
    if not current_statement:
        reasons.append("snapshot_stale")
    stale_quotes = any(row["trade_date"] < reference_day for row in quotes.values())
    if stale_quotes:
        reasons.append("price_stale")
    reliable = (current_statement and not holdings.reasons and not stale_quotes
                and not snapshot.missing_prices and not snapshot.unverified_classifications)
    status = "yellow" if snapshot.status == "green" and not reliable else snapshot.status
    return RiskView(
        status=status,
        reason_codes=tuple(dict.fromkeys(reasons)),
        net_asset=snapshot.net_asset,
        cash_ratio=snapshot.cash_ratio,
        stock_to_nav=snapshot.stock_to_nav,
        single_stock_weights=MappingProxyType(dict(snapshot.single_stock_weights)),
        group_weights=MappingProxyType(dict(snapshot.group_weights)),
        missing_prices=snapshot.missing_prices,
        unverified_classifications=snapshot.unverified_classifications,
        state_fidelity_complete=True,
        reliable_for_execution=reliable,
    )


def positions(
    conn: sqlite3.Connection, account_id: str, as_of: date, *, holdings: HoldingsView | None = None,
) -> tuple[str | None, tuple[PositionRow, ...]]:
    loaded = holdings or holdings_at(conn, account_id, as_of)
    snapshot_date = loaded.snapshot_date
    reference_day = _reference_trading_day(conn, as_of)
    nav = None
    rows: list[PositionRow] = []
    quotes, classifications = replay.market_inputs_at(conn, as_of.isoformat(), tuple(loaded.positions), end_of_day(as_of))
    prices = {symbol: (row["trade_date"], Decimal(row["close"])) for symbol, row in quotes.items()}
    market_values = {
        symbol: loaded.positions[symbol].quantity * prices[symbol][1]
        for symbol in prices
        if symbol in loaded.positions
    }
    total = sum(market_values.values(), start=Decimal("0"))
    if loaded.state is not None and len(market_values) == len(loaded.positions):
        cash = loaded.state.cash
        nav = cash + total - loaded.state.debt
    for symbol, position in sorted(loaded.positions.items()):
        price_date, price = prices.get(symbol, (None, None))
        if price is None:
            price_status = "missing"
        elif date.fromisoformat(price_date) < reference_day:
            price_status = "stale"
        else:
            price_status = "ok"
        classification = classifications.get(symbol)
        if classification is None:
            classification_status = "missing"
        elif classification["verification_status"] != "verified":
            classification_status = "unverified"
        else:
            classification_status = "verified"
        market_value = market_values.get(symbol)
        rows.append(PositionRow(
            symbol=symbol,
            name=position.name,
            quantity=position.quantity,
            average_cost=position.average_cost,
            market_price=price,
            price_date=price_date,
            market_value=market_value,
            weight=None if (market_value is None or not nav) else market_value / nav,
            price_status=price_status,
            classification_status=classification_status,
        ))
    return snapshot_date, tuple(rows)


def exposure(risk: RiskView, prefix: str) -> Sequence[tuple[str, Decimal]]:
    return sorted(
        (key.split(":", 1)[1], value)
        for key, value in risk.group_weights.items()
        if key.startswith(f"{prefix}:")
    )


def equity_series(conn: sqlite3.Connection, account_id: str, limit: int = 60, *, as_of: date | None = None) -> tuple[tuple[str, str], ...]:
    as_of = as_of or datetime.now(SHANGHAI).date()
    rows = conn.execute(
        "SELECT as_of_date, net_asset FROM account_snapshots "
        "WHERE account_id = ? AND as_of_date <= ? AND net_asset IS NOT NULL ORDER BY as_of_date DESC LIMIT ?",
        (account_id, as_of.isoformat(), max(1, min(limit, 365))),
    ).fetchall()
    return tuple((row["as_of_date"], row["net_asset"]) for row in reversed(rows))
