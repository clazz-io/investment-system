"""Source-account closing statements in original currency. No household mapping here."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, localcontext
from zoneinfo import ZoneInfo

from .broker_activity import reconcile, subtotals
from .broker_scalars import decimal, identifier, instant, integer, rounded, utc
from .listing_identity import AMERICA, class_and_currency, model_gap, normalize_listing
from .research_store import dec, digest
from .research_store import text as original_text

COLUMNS = (
    "account",
    "kind",
    "currency",
    "cashMinor",
    "debtMinor",
    "financing",
    "exchange",
    "symbol",
    "issuerId",
    "name",
    "shareClass",
    "quantity",
    "price",
    "costMinor",
    "valuedAt",
    "adrRatio",
    "evidence",
)


def text(obj, key):
    result = original_text(obj, key)
    if len(result.encode("utf-16-le")) > 1024 or "\0" in result:
        raise ValueError("unsupported text")
    return result


def rows(data, mapping=None):
    """Map canonical fields to the broker's header names. Reject unmapped nonempty data."""
    if mapping is not None and not isinstance(mapping, dict):
        raise ValueError("column mapping must be an object")
    if len(data) > 4 << 20:
        raise ValueError("CSV too large")
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    fields = reader.fieldnames
    mapping = mapping or {}
    source = {mapping.get(k, k): k for k in COLUMNS}
    if (
        not fields
        or len(fields) != len(set(fields))
        or not set(mapping) <= set(COLUMNS)
        or set(fields) != set(source)
        or len(source) != len(COLUMNS)
    ):
        raise ValueError("unexpected, missing or duplicate CSV columns")
    result = []
    for n, row in enumerate(reader, 2):
        if None in row or None in row.values() or n > 10001:
            raise ValueError("invalid CSV shape or too many rows")
        result.append({source[k]: v.strip() for k, v in row.items()})
    return result


def exchange_zone(exchange):
    if exchange in AMERICA:
        return ZoneInfo("America/New_York")
    return ZoneInfo("Asia/Hong_Kong" if exchange == "HKEX" else "Asia/Shanghai")


def market_gap(calendar, exchange, valued, cutoff):
    """One sourced session or closure per local date from the quote to the report.

    Never infer holidays from another exchange's trading date. Early closes are data.
    """
    tz = exchange_zone(exchange)
    day, last = valued.astimezone(tz).date(), cutoff.astimezone(tz).date()
    if valued > cutoff:
        raise ValueError("quote after cutoff")
    if (last - day).days > 14:
        return "stale"
    initial = day
    while day <= last:
        item = calendar.get((exchange, day.isoformat()))
        if not item:
            return "missing-calendar"
        raw = item["close"]
        if raw is not None:
            close = instant(raw)
            if close.astimezone(tz).date() != day:
                raise ValueError("calendar close conflicts with local day")
            if day == initial and close != valued:
                return "close-mismatch"
            if day != initial and close <= cutoff:
                return "stale"
        elif day == initial:
            return "closed"
        day += timedelta(days=1)
    return None


def cash_line(row, convert):
    amount, debt = integer(row["cashMinor"]), integer(row["debtMinor"], False)
    basis = row["financing"]
    if basis not in {"separate", "included", "overdraft"}:
        raise ValueError("cash/debt basis required")
    if amount < 0:
        if basis == "included":
            if debt < -amount:
                raise ValueError("debt does not cover negative cash")
        else:
            if basis == "overdraft" and debt:
                raise ValueError("ambiguous negative cash and financing")
            debt -= amount
        amount = 0
    elif basis != "separate":
        raise ValueError("negative-cash basis requires a negative balance")
    return dict(
        currency=row["currency"],
        cashMinor=str(amount),
        debtMinor=str(debt),
        cashFen=convert(amount),
        debtFen=convert(debt),
        rawCashMinor=row["cashMinor"],
        rawDebtMinor=row["debtMinor"],
        financing=basis,
        evidence=text(row, "evidence"),
    )


def position(row, calendar, cutoff, convert, gaps, research):
    exchange, symbol = normalize_listing(row["exchange"], row["symbol"])
    share, ccy = class_and_currency(exchange, row["shareClass"], row["currency"])
    if row["adrRatio"] and share != "ADR":
        raise ValueError("ratio only applies to ADR")
    identity = f"{exchange}:{symbol}"
    quantity = decimal(row["quantity"])
    cost = str(integer(row["costMinor"], False)) if row["costMinor"] else None
    ratio = dec(decimal(row["adrRatio"])) if row["adrRatio"] else None
    price = decimal(row["price"]) if row["price"] else None
    valued = instant(row["valuedAt"]) if row["valuedAt"] else None
    if valued and valued > cutoff:
        raise ValueError("future valuation")
    market = None
    if price is None or valued is None:
        gaps.add("missing-quote:" + identity)
    else:
        reason = market_gap(calendar, exchange, valued, cutoff)
        if reason:
            gaps.add(reason + ":" + identity)
        market = rounded(quantity * price * 100)
        integer(str(market), False)
    model = model_gap(dict(exchange=exchange, share_class=share, quote_ccy=ccy))
    if share == "ADR" and not ratio:
        model += "，缺 ADR 比例，无法换算普通股数量"
    item = dict(
        securityId=identity,
        issuerId=identifier(row["issuerId"]),
        name=text(row, "name"),
        exchange=exchange,
        symbol=symbol,
        rawSymbol=row["symbol"],
        shareClass=share,
        currency=ccy,
        quantity=dec(quantity),
        price=dec(price) if price else None,
        costMinor=cost,
        adrRatio=ratio,
        marketMinor=str(market) if market is not None else None,
        marketFen=convert(market),
        valuedAt=utc(valued) if valued else None,
        review="待关联已核验研究",
        valuation=model or "尚无核准估值",
        evidence=text(row, "evidence"),
    )
    if research is not None:
        research.enrich(item, model)
    return item


def project(meta, entries, research=None):
    with localcontext() as ctx:
        ctx.prec = 96
        return _project(meta, entries, research)


def _project(meta, entries, research):
    cutoff = instant(meta["asOf"])
    known = instant(meta["knownAt"])
    if cutoff > known or known > datetime.now(timezone.utc):
        raise ValueError("invalid observation window")
    version = integer(meta["revision"], False)
    if not 1 <= version < 2**63:
        raise ValueError("revision outside allowed range")
    fx_version = identifier(meta["fxVersion"])
    calendar = {}
    for item in meta["calendar"]:
        key = item["exchange"], date.fromisoformat(item["date"]).isoformat()
        text(item, "source")
        if key in calendar:
            raise ValueError("duplicate session")
        calendar[key] = item
    rates = {"CNY": Decimal(1)}
    fx = []
    stale = set()
    for item in meta["fx"]:
        ccy = item["from"]
        at = instant(item["at"])
        if (
            ccy not in {"HKD", "USD"}
            or item["to"] != "CNY"
            or ccy in rates
            or at > cutoff
            or item["version"] != fx_version
        ):
            raise ValueError("unexpected FX pair, version or timestamp")
        if cutoff - at > timedelta(days=7):
            stale.add(ccy)
        rates[ccy] = decimal(item["rate"], 12)
        fx.append(
            {
                "from": ccy,
                "to": "CNY",
                "rate": dec(rates[ccy]),
                "at": utc(at),
                "source": text(item, "source"),
                "version": fx_version,
            }
        )
    statement_date = date.fromisoformat(meta["statementDate"])
    report_date = cutoff.astimezone(ZoneInfo("Asia/Shanghai")).date()
    if statement_date > report_date:
        raise ValueError("future statement date")
    result = []
    expected = set()
    all_gaps = set()
    identities = {}
    by_account = {}
    for row in entries:
        by_account.setdefault(identifier(row["account"]), []).append(row)
    if not 0 < len(meta["accounts"]) <= 100:
        raise ValueError("invalid broker scope")
    for source in meta["accounts"]:
        account = identifier(source["id"])
        if account in expected:
            raise ValueError("duplicate account")
        expected.add(account)
        gaps = set()
        cash, positions = {}, {}
        for row in by_account.pop(account, []):
            ccy = row["currency"]
            if ccy not in {"CNY", "HKD", "USD"}:
                raise ValueError("unsupported currency")
            if ccy not in rates:
                gaps.add("missing-fx:" + ccy)
            if ccy in stale:
                gaps.add("stale-fx:" + ccy)

            def convert(amount, currency=ccy):
                if amount is None or currency not in rates:
                    return None
                value = rounded(amount * rates[currency])
                if value >= 10**27:
                    raise ValueError("out of range converted amount")
                return str(value)

            if row["kind"] == "cash":
                if ccy in cash or any(row[k] for k in COLUMNS[6:-1]):
                    raise ValueError("repeated or ambiguous cash row")
                cash[ccy] = cash_line(row, convert)
            elif row["kind"] == "position":
                if any(row[k] for k in COLUMNS[3:6]):
                    raise ValueError("cash/debt in position row")
                p = position(row, calendar, cutoff, convert, gaps, research)
                sid = p["securityId"]
                info = (p["issuerId"], p["shareClass"], p["currency"], p["exchange"], p["symbol"])
                if sid in positions or identities.setdefault(sid, info) != info:
                    raise ValueError("unresolved identity or duplicate position")
                positions[sid] = p
            else:
                raise ValueError("unsupported row type")
        nav = source.get("navFen")
        if not all(isinstance(source.get(key, False), bool) for key in ("stale", "incomplete")):
            raise ValueError("status flags must be boolean")
        if nav is not None:
            integer(nav)
        if not cash:
            gaps.add("nav-only" if not positions and nav is not None else "missing-cash")
        if nav is None:
            gaps.add("missing-reconciliation")
        if not cash and source.get("flowFen") is not None:
            gaps.add("unverified-cash-flow")
        if source.get("incomplete"):
            gaps.add("incomplete-statement")
        if source.get("stale") or (report_date - statement_date).days > 7:
            gaps.add("stale-statement")
        assets = debt = None
        if not gaps:
            assets = sum(int(c["cashFen"]) for c in cash.values()) + sum(
                int(p["marketFen"]) for p in positions.values()
            )
            debt = sum(int(c["debtFen"]) for c in cash.values())
            if max(assets, debt) >= 10**27:
                raise ValueError("out of range account balance")
            if str(assets - debt) != nav:
                raise ValueError("account NAV does not reconcile")
        for field in ("flowFen", "fxEffectFen"):
            if source.get(field) is not None:
                integer(source[field])
        market_pnl = source.get("marketPnlFen")
        if market_pnl is not None:
            if (
                not isinstance(market_pnl, dict)
                or set(market_pnl) != {"cn", "hk", "us"}
                or version == 1
                or gaps
                or source.get("flowFen") is None
                or source.get("fxEffectFen") is None
            ):
                raise ValueError("incomplete market attribution")
            for value in market_pnl.values():
                integer(value)
        activities = reconcile(source, cash, positions, cutoff)
        all_gaps.update(gaps)
        result.append(
            dict(
                id=account,
                name=text(source, "name"),
                cash=list(cash.values()),
                positions=list(positions.values()),
                assetsFen=str(assets) if assets is not None else None,
                debtFen=str(debt) if debt is not None else None,
                netFen=nav if not gaps or gaps == {"nav-only"} else None,
                native=subtotals(cash, positions),
                activities=activities,
                reportedNetFen=nav,
                flowFen=source.get("flowFen"),
                fxEffectFen=source.get("fxEffectFen"),
                **({"marketPnlFen": market_pnl} if market_pnl is not None else {}),
                gaps=sorted(gaps),
            )
        )
    if by_account or not expected:
        raise ValueError("incomplete account scope declaration")
    status = (
        "verified"
        if not all_gaps
        else "nav_only"
        if all_gaps == {"nav-only"}
        else "stale"
        if any(g.startswith("stale") for g in all_gaps)
        else "partial"
    )
    if not isinstance(meta.get("demo", False), bool):
        raise ValueError("demo must be boolean")
    return dict(
        contract="wealthos.investment.v2",
        demo=meta.get("demo", False),
        producer=identifier(meta["producer"]),
        scope=identifier(meta["scope"]),
        snapshotId=identifier(meta["snapshotId"]),
        revision=meta["revision"],
        researchVersion=research.version if research else "0",
        fxVersion=fx_version,
        asOf=utc(cutoff),
        knownAt=utc(known),
        statementDate=statement_date.isoformat(),
        evidence=text(meta, "evidence"),
        status=status,
        gaps=sorted(all_gaps),
        fx=fx,
        reportingCurrency="CNY",
        completeness="components" if status == "verified" else "incomplete",
        freshness="stale" if status == "stale" else "as-of" if status == "verified" else "unknown",
        sourceDigest=digest([meta, entries]),
        calendarDigest=digest(meta["calendar"]),
        accounts=result,
    )
