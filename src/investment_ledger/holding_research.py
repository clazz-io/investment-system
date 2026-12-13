"""Read-only comparison of known ledger exposures and versioned research cards."""

from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal

from .app.queries.health import _reference_trading_day
from .app.queries.portfolios import holdings_at, positions, risk_view
from .cockpit_history import SHANGHAI, end_of_day
from .opportunities import compare, provenance, security, timestamp, value
from .research_pools import queue


def decision_gap(row, cutoff):
    if row["exchange"] != "HKEX":
        return None
    try:
        checks = row["market_checks"]
        provenance(checks, cutoff)
        if (
            timestamp(checks["at"]) != cutoff
            or timestamp(checks["known_at"]) != cutoff
            or checks.get("session") != "open"
        ):
            return "HKEX closed or session unconfirmed at quote instant"
        if checks.get("actions_reconciled") is not True:
            return "corporate action coverage incomplete"
        fx = row["fx"]
        provenance(fx, cutoff)
        if (
            (fx["from"], fx["to"], timestamp(fx["at"])) != ("CNY", "HKD", cutoff)
            or timestamp(fx["known_at"]) != cutoff
            or value(fx, "rate") <= 0
        ):
            return "missing comparable CNY/HKD rate"
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        return f"incomplete HKEX evidence: {exc}"
    return None


def instrument_key(symbol, exchange):
    aliases = {"SH": "SSE", "SZ": "SZSE", "BJ": "BSE", "HK": "HKEX"}
    market = aliases.get(exchange, exchange)
    from .listing_identity import AMERICA, normalize_listing
    if market in AMERICA:
        return normalize_listing(market, symbol)
    code, dot, suffix = symbol.partition(".")
    if dot and aliases.get(suffix) != market:
        raise ValueError("inconsistent market suffix")
    return security(dict(exchange=market, code=code))


def holding_research(conn, account, doc, *, research_conn=None):
    valuations = compare(doc)
    cutoff = valuations[0]["as_of"]
    instant = datetime.fromisoformat(cutoff).astimezone(SHANGHAI)
    day = instant.date()
    if instant < end_of_day(day):
        day -= timedelta(days=1)
    holdings = holdings_at(conn, account, day)
    risk = risk_view(conn, account, day, holdings=holdings)
    cards = defaultdict(list)
    for card in queue(research_conn if research_conn is not None else conn, instant):
        cards[(card["exchange"], card["code"])].append(card)

    reasons = list(holdings.reasons)
    if holdings.snapshot_date and holdings.snapshot_date < _reference_trading_day(conn, day).isoformat():
        reasons.append("snapshot_stale")
    observed, unresolved = {}, []
    # A statement received after this ledger day must not expose future positions.
    visible = holdings.status in ("verified", "rebuilt") and "snapshot_not_known_at_cutoff" not in reasons
    position_rows = positions(conn, account, day, holdings=holdings)[1] if visible else ()
    for item in position_rows:
        instrument = conn.execute(
            "SELECT exchange FROM instruments WHERE symbol=?", (item.symbol,)
        ).fetchone()
        try:
            key = instrument_key(item.symbol, instrument[0] if instrument else None)
        except ValueError:
            unresolved.append(item.symbol)
            continue
        if key in observed:
            unresolved.extend([observed[key]["symbol"], item.symbol])
            continue
        observed[key] = dict(
            symbol=item.symbol,
            quantity=str(item.quantity),
            weight=str(item.weight)
            if item.weight is not None and item.weight_status == "ok" and item.price_status == "ok"
            else None,
            price_status=item.price_status,
            price_date=item.price_date,
        )
    if unresolved:
        reasons.append("ambiguous_instrument")
    complete = visible and not reasons
    if not complete or any(p["price_status"] != "ok" for p in observed.values()):
        for item in observed.values():
            item["weight"] = None
    results = []
    for r in valuations:
        key = r["exchange"], r["code"]
        gap = r.get("reason") or decision_gap(r["inputs"], cutoff)
        if not cards[key]:
            gap = gap or "no visible research card"
        if not complete:
            gap = gap or "incomplete portfolio at cutoff"
        results.append(
            dict(
                exchange=key[0],
                code=key[1],
                cards=cards[key],
                holding=observed.get(key),
                role="unknown" if not complete else "holding" if key in observed else "candidate",
                margin=None if gap else r["margin"],
                reason=gap,
            )
        )
    candidates = [r for r in results if r["role"] == "candidate" and r["margin"] is not None]
    best = max(candidates, key=lambda r: Decimal(r["margin"]), default=None)
    for r in results:
        if r["role"] == "holding" and r["margin"] is not None and best:
            r["candidate_comparison"] = dict(
                exchange=best["exchange"],
                code=best["code"],
                margin_difference=str(Decimal(best["margin"]) - Decimal(r["margin"])),
            )
    represented = {(r["exchange"], r["code"]): r for r in results}
    uncovered = []
    for key, position in observed.items():
        row = represented.get(key)
        if not row or row["margin"] is None:
            uncovered.append(
                dict(
                    exchange=key[0],
                    code=key[1],
                    **position,
                    reason=row["reason"] if row else "no scenario supplied",
                )
            )
    reliable = complete and risk is not None and risk.reliable_for_execution
    return dict(
        as_of=cutoff,
        ledger_day=str(day),
        snapshot_date=holdings.snapshot_date,
        holdings_status=holdings.status,
        holdings_reasons=reasons,
        unidentified_holdings=unresolved,
        uncovered_holdings=uncovered,
        observed_risk=None
        if risk is None
        else dict(
            status=risk.status,
            reasons=risk.reason_codes,
            group_weights={k: str(v) for k, v in risk.group_weights.items()} if reliable else None,
        ),
        comparisons=results,
    )
