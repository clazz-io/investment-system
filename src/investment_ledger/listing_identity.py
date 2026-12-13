"""Format checks only. A normalized identifier is not evidence that an instrument exists."""

import re

MAINLAND = {"SSE", "SZSE", "BSE"}
AMERICA = {"NASDAQ", "NYSE", "NYSEARCA"}
SUFFIXES = {"SH": "SSE", "SZ": "SZSE", "BJ": "BSE", "HK": "HKEX"}
SUFFIXES.update({x: x for x in set(SUFFIXES.values()) | AMERICA})
VENUES = dict(SUFFIXES, 上海="SSE", 深圳="SZSE", 北京="BSE", 香港="HKEX")


def mainland_exchange(code):
    if code.startswith(("4", "8", "920")):
        return "BSE"
    if code.startswith(("5", "6", "9")):
        return "SSE"
    if code.startswith(("0", "1", "2", "3")):
        return "SZSE"
    raise ValueError("unknown mainland code")


def mainland(value, row, venue=None):
    """Legacy numeric ledger has no market in its PK. Reject ambiguous or foreign input."""
    raw = str(value or "").strip().upper()
    match = re.fullmatch(r"(SH|SZ|BJ)?([0-9]{6})(?:\.(SH|SZ|BJ|SSE|SZSE|BSE))?", raw)
    if not match:
        raise ValueError(f"row {row}: invalid symbol for mainland ledger")
    prefix, code, suffix = match.groups()
    claimed = [prefix, suffix, str(venue or "").strip().upper()]
    if any(v and VENUES.get(v) != mainland_exchange(code) for v in claimed):
        raise ValueError(f"row {row}: conflicting market for symbol")
    mainland_exchange(code)
    return code


def require_same_listing(conn, symbol):
    stored = conn.execute("SELECT exchange FROM instruments WHERE symbol=?", (symbol,)).fetchone()
    if stored and VENUES.get(stored[0]) != mainland_exchange(symbol):
        raise ValueError("existing exchange conflicts with symbol")


def security(row):
    exchange, raw = row.get("exchange"), row.get("code")
    if not isinstance(exchange, str) or not isinstance(raw, str):
        raise ValueError("exchange and code must be text")
    if exchange in AMERICA:
        # Dots can be part of the US share class ticker. Never split at the first dot.
        if not re.fullmatch(r"[A-Z]{1,8}(?:[.-][A-Z])?", raw):
            raise ValueError("invalid exchange or security code")
        return exchange, raw
    width = 5 if exchange == "HKEX" else 6 if exchange in MAINLAND else 0
    if not width or not re.fullmatch(r"[0-9]{1,%d}" % width, raw):
        raise ValueError("invalid exchange or security code")
    return exchange, raw.zfill(width)


def normalize_listing(exchange, symbol):
    """On account imports the venue must be supplied even if the ticker has a suffix."""
    if not isinstance(symbol, str) or not isinstance(exchange, str):
        raise ValueError("exchange and symbol required")
    venue = VENUES.get(exchange.upper())
    raw = symbol.upper()
    code, dot, suffix = raw.rpartition(".")
    if dot and suffix in SUFFIXES:
        if venue != SUFFIXES[suffix]:
            raise ValueError("conflicting exchange suffix")
        raw = code
    if venue in MAINLAND:
        raw = mainland(raw, 0, venue)
    return security(dict(exchange=venue, code=raw))


def class_and_currency(exchange, share_class, currency):
    classes = (
        {"A", "ETF"}
        if exchange in MAINLAND
        else {"H", "ORDINARY", "ETF"}
        if exchange == "HKEX"
        else {"ORDINARY", "ADR", "ETF"}
    )
    if share_class not in classes or currency not in {"CNY", "HKD", "USD"}:
        raise ValueError("unsupported share class or quote currency")
    return share_class, currency


def model_gap(listing):
    if listing["exchange"] in AMERICA or listing.get("share_class") not in {"A", "H"}:
        return "A/H 股普通企业模型不适用于此类证券"
    if listing.get("quote_ccy") != ("HKD" if listing["exchange"] == "HKEX" else "CNY"):
        return "估值模型不支持该报价币种"
    return None
