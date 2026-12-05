"""Portfolio read models: positions, risk and exposure from the same domain
functions the CLI uses — never a second implementation of the math."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from types import MappingProxyType
from typing import Mapping, Sequence

from ... import replay
from ...db import account_reference
from ...holdings import load_snapshot_state
from ...risk import InstrumentClassification, Rules, evaluate_portfolio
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


def account_summary(conn: sqlite3.Connection, account_id: str, as_of: date) -> AccountSummary | None:
    row = conn.execute(
        "SELECT account_id, account_type, display_name, account_ref FROM accounts "
        "WHERE account_id = ?",
        (account_id,),
    ).fetchone()
    if row is None:
        return None
    snapshot = conn.execute(
        "SELECT as_of_date, verification_status FROM account_snapshots "
        "WHERE account_id = ? AND as_of_date <= ? ORDER BY as_of_date DESC LIMIT 1",
        (account_id, as_of.isoformat()),
    ).fetchone()
    return AccountSummary(
        account_ref=row["account_ref"] or account_reference(account_id),
        display_name=row["display_name"] or (row["account_ref"] or account_reference(account_id)),
        account_type=row["account_type"],
        snapshot_date=None if snapshot is None else snapshot["as_of_date"],
        snapshot_verified=snapshot is not None and snapshot["verification_status"] == "verified",
        state_available=snapshot is not None and snapshot["verification_status"] == "verified",
    )


def active_rules(conn: sqlite3.Connection, scope: str = "risk") -> Rules | None:
    """Load the rule version recorded as active, falling back to the newest
    stored version so the read model works on ledgers predating active_rules."""
    from ...risk import Rules as _Rules
    import json

    row = conn.execute(
        "SELECT rule_id FROM active_rules WHERE scope = ?", (scope,)
    ).fetchone()
    rule_row = None
    if row is not None:
        rule_row = conn.execute(
            "SELECT rules_json FROM rule_versions WHERE rule_id = ?", (row["rule_id"],)
        ).fetchone()
    if rule_row is None:
        rule_row = conn.execute(
            "SELECT rules_json FROM rule_versions ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
    if rule_row is None:
        return None
    try:
        return _Rules.from_payload(json.loads(rule_row["rules_json"]))
    except (ValueError, TypeError):
        return None


def snapshot_state(conn: sqlite3.Connection, account_id: str, as_of: date):
    snapshot_date = conn.execute(
        "SELECT MAX(as_of_date) AS day FROM account_snapshots "
        "WHERE account_id = ? AND as_of_date <= ?",
        (account_id, as_of.isoformat()),
    ).fetchone()["day"]
    if snapshot_date is None:
        return None, None
    return snapshot_date, load_snapshot_state(conn, account_id, snapshot_date)


def risk_view(
    conn: sqlite3.Connection, account_id: str, as_of: date, rules: Rules | None = None
) -> RiskView | None:
    rules = rules if rules is not None else active_rules(conn)
    if rules is None:
        return None
    snapshot_date, loaded = snapshot_state(conn, account_id, as_of)
    if loaded is None or loaded.state is None:
        return None
    prices = replay.prices_as_of(conn, as_of.isoformat())
    classifications = replay.classifications_as_of(conn, as_of.isoformat())
    snapshot = evaluate_portfolio(loaded.state, prices, classifications, rules)
    state_fidelity = loaded.verified
    reliable = bool(
        state_fidelity and not snapshot.missing_prices and not snapshot.unverified_classifications
    )
    reasons = list(snapshot.reason_codes)
    if not state_fidelity:
        reasons.append("state_replay_incomplete")
    status = snapshot.status
    if status == "green" and not state_fidelity:
        status = "yellow"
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
        state_fidelity_complete=state_fidelity,
        reliable_for_execution=reliable,
    )


def positions(
    conn: sqlite3.Connection, account_id: str, as_of: date
) -> tuple[str | None, tuple[PositionRow, ...]]:
    snapshot_date, loaded = snapshot_state(conn, account_id, as_of)
    if snapshot_date is None or loaded is None:
        return None, ()
    reference_day = _reference_trading_day(conn, as_of)
    nav = None
    rows: list[PositionRow] = []
    prices: dict[str, tuple[str, Decimal]] = {}
    for symbol in loaded.positions:
        price_row = conn.execute(
            "SELECT trade_date, close FROM market_prices WHERE symbol = ? AND trade_date <= ? "
            "ORDER BY trade_date DESC, CASE WHEN adjustment = 'qfq' THEN 0 ELSE 1 END LIMIT 1",
            (symbol, as_of.isoformat()),
        ).fetchone()
        if price_row is not None:
            prices[symbol] = (price_row["trade_date"], Decimal(price_row["close"]))
    market_values = {
        symbol: loaded.positions[symbol].quantity * prices[symbol][1]
        for symbol in prices
        if symbol in loaded.positions
    }
    total = sum(market_values.values(), start=Decimal("0"))
    if loaded.state is not None:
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
        classification = conn.execute(
            "SELECT classification_id, verification_status FROM instrument_classifications "
            "WHERE symbol = ? AND valid_from <= ? AND (valid_to IS NULL OR valid_to >= ?) "
            "ORDER BY valid_from DESC LIMIT 1",
            (symbol, as_of.isoformat(), as_of.isoformat()),
        ).fetchone()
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


def equity_series(conn: sqlite3.Connection, account_id: str, limit: int = 60) -> tuple[tuple[str, str], ...]:
    rows = conn.execute(
        "SELECT as_of_date, net_asset FROM account_snapshots "
        "WHERE account_id = ? AND net_asset IS NOT NULL ORDER BY as_of_date DESC LIMIT ?",
        (account_id, max(1, min(limit, 365))),
    ).fetchall()
    return tuple((row["as_of_date"], row["net_asset"]) for row in reversed(rows))
