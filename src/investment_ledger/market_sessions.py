"""Exchange-local close evidence for research. No account or execution decisions."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from .research_store import digest, stamp


def exchange_zone(exchange):
    return ZoneInfo("Asia/Hong_Kong" if exchange == "HKEX" else "Asia/Shanghai")


def record_session(book, exchange, day, source, fields):
    """Same-source corrections supersede. Independent sources must agree."""
    key = digest([exchange, day])
    old = book.get("calendar_session", key, False)
    sources = old["data"]["sources"] if old else {}
    if not old:
        # Preserve an independent, pre-versioning witness before the index upsert.
        # Record it at first observation, never at the historical trading date.
        prior = book.conn.execute(
            "SELECT source, is_open, session_open_at, session_close_at, verification_status "
            "FROM exchange_calendar WHERE exchange=? AND trade_date=?", (exchange, day)
        ).fetchone()
        if prior and prior[0] != source:
            sources[prior[0]] = dict(
                is_open=prior[1], session_open_at=prior[2], session_close_at=prior[3],
                verification_status=prior[4], closure_kind=None,
            )
    if sources.get(source) != fields:
        sources[source] = fields
        book.add("calendar_session", dict(exchange=exchange, day=day, sources=sources), key)


def _instant(value, day, zone):
    if not value:
        raise ValueError("missing calendar close")
    try:
        moment = datetime.combine(day, time.fromisoformat(value))
    except ValueError:
        moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=zone)
    moment = moment.astimezone(zone)
    if moment.date() != day:
        raise ValueError("calendar time outside session")
    return stamp(moment)


def _session(book, exchange, day, pinned):
    key = digest([exchange, day.isoformat()])
    version = book.get("calendar_session", key, False)
    if version:
        entries = version["data"]["sources"]
        proof = {"calendar_ref": version["ref"]}
    else:
        # Never read a future upsert through the old unversioned index.
        if book.conn.execute(
            "SELECT 1 FROM research_versions WHERE kind='calendar_session' AND oid=?", (key,)
        ).fetchone():
            return pinned
        row = book.conn.execute(
            "SELECT * FROM exchange_calendar WHERE exchange=? AND trade_date=?",
            (exchange, day.isoformat()),
        ).fetchone()
        if row is None:
            return None
        entries = {row["source"]: dict(row)}
        proof = {"legacy_hash": digest(dict(row))}
    zone = exchange_zone(exchange)
    sessions = set()
    for source, entry in entries.items():
        if not source.strip() or entry["verification_status"] != "verified":
            raise ValueError("unverified calendar session")
        if entry["is_open"]:
            close = _instant(entry["session_close_at"], day, zone)
            if entry["session_open_at"] and _instant(entry["session_open_at"], day, zone) >= close:
                raise ValueError("conflicting calendar interval")
            sessions.add(close)
        elif entry["session_close_at"] or entry["session_open_at"]:
            raise ValueError("conflicting closed session")
        else:
            sessions.add(None)
    if len(sessions) != 1:
        raise ValueError("conflicting calendar sources")
    close = sessions.pop()
    if close:
        local = datetime.fromisoformat(close).astimezone(zone)
        if exchange == "HKEX" and local.hour == 12:
            status = "half"
        elif local.hour == (16 if exchange == "HKEX" else 15):
            status = "full"
        else:
            raise ValueError("unsupported calendar close")
        if local.minute > 10:
            raise ValueError("invalid calendar close")
    else:
        status = next((r["closure_kind"] for r in entries.values() if r.get("closure_kind")), "closed")
    return dict(proof, status=status, close=close)


def coverage(book, exchange, quote, *, pinned=None):
    """Reconcile every local day up to the declared coverage, not just the quote date."""
    zone = exchange_zone(exchange)
    at, through = stamp(quote["quote_at"]), stamp(quote["coverage_until"])
    day = datetime.fromisoformat(at).astimezone(zone).date()
    days = (datetime.fromisoformat(through).astimezone(zone).date() - day).days
    if not 0 <= days <= 10:
        raise ValueError("stale close")
    closed = quote.get("closed_dates", [])
    if not isinstance(closed, list) or not all(isinstance(d, str) for d in closed):
        raise ValueError("invalid calendar dates")
    sessions = {}
    for n in range(days + 1):
        date = day + timedelta(days=n)
        key = date.isoformat()
        session = _session(book, exchange, date, (pinned or {}).get(key))
        if n == 0:
            # A verified quote includes the original session locator for that day.
            if session is None:
                session = dict(status=quote["session"], close=at)
            if session["close"] != at or session["status"] != quote["session"]:
                raise ValueError("conflicting verified market calendar")
        elif session is None:
            if date.weekday() < 5:
                raise ValueError("missing intervening calendar session")
            session = dict(status="weekend", close=None)
        elif session["close"] and (session["close"] <= through or date.weekday() >= 5):
            raise ValueError("conflicting intervening calendar session")
        sessions[key] = session
    if any(key not in sessions or sessions[key]["close"] for key in closed):
        raise ValueError("closed_dates conflicts with calendar")
    return sessions


def check_sessions(book, quote):
    exchange = book.exact(quote["mapping_ref"])["data"]["exchange"]
    pinned = quote.get("calendar_evidence")
    current = coverage(book, exchange, quote, pinned=pinned)
    if pinned is not None and current != pinned:
        raise ValueError("calendar_changed")
    return current


def later_close_due(book, quote):
    """An elapsed exchange close shortens the model's outer age limit."""
    exchange = book.exact(quote["mapping_ref"])["data"]["exchange"]
    zone = exchange_zone(exchange)
    day = datetime.fromisoformat(quote["quote_at"]).astimezone(zone).date()
    today = datetime.fromisoformat(book.at).astimezone(zone).date()
    for offset in range(1, (today - day).days + 1):
        date = day + timedelta(days=offset)
        try:
            session = _session(book, exchange, date, None)
        except ValueError:
            return True
        if session:
            if session["close"] and session["close"] <= book.at:
                return True
        elif date.weekday() < 5:
            # A missing session proves neither trading nor a holiday. Do not
            # carry a price beyond the earliest possible local close (HK half day).
            earliest = datetime.combine(date, time(12 if exchange == "HKEX" else 15), zone)
            if stamp(earliest) <= book.at:
                return True
    return False
