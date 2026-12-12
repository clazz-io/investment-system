"""Immutable research-only pool snapshots. Imports never register instruments."""

import hashlib
import json
import re

from .app import audit
from .app.calendar import register_utc_clock, utc_instant
from .app.ports import Actor
from .app.uow import write_unit
from .db import validate_schema
from .opportunities import security


def fields(obj, required, optional=()):
    if not isinstance(obj, dict) or not set(required) <= obj.keys() <= set(required) | set(optional):
        raise ValueError(f"expected fields {required}, optional {optional}")
    for key, value in obj.items():
        if key not in ("version", "members", "rank") and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f"{key} requires nonempty text")


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    return obj


def read_json(raw, limit=2 << 20):
    if len(raw if isinstance(raw, bytes) else raw.encode()) > limit:
        raise ValueError("input too large")

    def check(value, depth=0):
        if depth > 24:
            raise ValueError("JSON nesting too deep")
        if isinstance(value, (dict, list)):
            for child in value.values() if isinstance(value, dict) else value:
                check(child, depth + 1)

    def invalid(token):
        raise ValueError(f"invalid JSON number: {token}")

    def finite(token):
        import math

        value = float(token)
        return value if math.isfinite(value) else invalid(token)

    try:
        data = json.loads(raw, object_pairs_hook=unique_keys, parse_constant=invalid, parse_float=finite)
        check(data)
        return data
    except RecursionError as exc:
        raise ValueError("JSON nesting too deep") from exc


def preview(raw):
    doc = read_json(raw, 5 << 20)
    fields(doc, ("pool", "version", "source", "members"))
    if type(doc["version"]) is not int or not 1 <= doc["version"] < 2**63:
        raise ValueError("version requires a positive SQLite integer")
    if not isinstance(doc["members"], list) or not doc["members"]:
        raise ValueError("members requires a nonempty list")
    if len(doc["members"]) > 1000:
        raise ValueError("maximum 1000 members")
    members = {}
    for card in doc["members"]:
        fields(
            card,
            ("exchange", "code", "name", "group", "stage"),
            ("thesis", "falsifier", "rank", "priority_tier", "watch_metric", "watch_direction"),
        )
        if "rank" in card and (type(card["rank"]) is not int or not 1 <= card["rank"] < 2**63):
            raise ValueError("rank requires a positive SQLite integer")
        if "priority_tier" in card and (card["priority_tier"] not in ("S", "A", "B") or "rank" not in card):
            raise ValueError("priority_tier requires S, A or B and a rank")
        if "watch_metric" in card or "watch_direction" in card:
            if (
                not re.fullmatch("[a-z][a-z0-9_]{0,63}", card.get("watch_metric", ""))
                or card.get("watch_direction") not in ("up", "down")
                or not card.get("falsifier")
            ):
                raise ValueError("metric watch requires a metric key, direction and falsifier")
        exchange, card["code"] = security(card)
        if card["group"] not in ("core", "watch", "reserve") or card["stage"] not in (
            "draft",
            "discovery",
            "research",
            "review",
            "screening",
            "candidate_review",
            "archived",
        ):
            raise ValueError("invalid group or stage")
        if card["stage"] == "review" and not {"thesis", "falsifier"} <= card.keys():
            raise ValueError("review requires thesis and falsifier")
        key = (exchange, card["code"])
        if key in members and members[key] != card:
            raise ValueError(f"conflicting cards for {key}")
        members[key] = card
    ranks = [card["rank"] for card in members.values() if "rank" in card]
    if len(set(ranks)) != len(ranks):
        raise ValueError("duplicate research rank in this pool version")
    doc["members"] = sorted(members.values(), key=lambda c: (c.get("rank", 2**63), c["exchange"], c["code"]))
    canonical = json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return doc, hashlib.sha256(canonical.encode()).hexdigest()


def import_status(conn, doc, receipt):
    if validate_schema(conn):
        raise ValueError("initialize or migrate the ledger first")
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='research_pool_versions'").fetchone():
        return "new"
    rows = conn.execute(
        "SELECT version,receipt FROM research_pool_versions WHERE pool=? AND version>=?",
        (doc["pool"], doc["version"]),
    ).fetchall()
    if any(row["receipt"] == receipt for row in rows):
        return "already_imported"
    if rows:
        raise ValueError("new content requires a higher pool version")
    return "new"


def save(conn, doc, receipt, now, *, confirmation=None):
    doc, actual = preview(json.dumps(doc, ensure_ascii=False))
    if actual != receipt:
        raise ValueError("confirmation does not match preview")
    stamp = utc_instant(now.isoformat())
    if not stamp:
        raise ValueError("import time requires timezone")
    with write_unit(conn):
        status = import_status(conn, doc, receipt)
        if confirmation is not None:
            previous = conn.execute(
                "SELECT confirmation FROM research_pool_seals WHERE pool=? AND version=?",
                (doc["pool"], doc["version"]),
            ).fetchone()
            expected = (
                previous[0] if previous and previous[0] else review_mapping(conn, doc, receipt, now)[0]
            )
            if confirmation != expected and not (status == "already_imported" and confirmation == receipt):
                raise ValueError("version_conflict: preview mapping again")
        if status == "already_imported":
            return status
        pool, version = doc["pool"], doc["version"]
        previous = conn.execute(
            "SELECT recorded_at FROM research_pool_versions WHERE pool=? ORDER BY version DESC LIMIT 1",
            (pool,),
        ).fetchone()
        if previous and stamp < utc_instant(previous["recorded_at"]):
            raise ValueError("cannot backdate a research pool revision")
        conn.execute(
            "INSERT INTO research_pool_versions VALUES (?,?,?,?,?)",
            (pool, version, doc["source"], stamp, receipt),
        )
        for card in doc["members"]:
            conn.execute(
                "INSERT INTO research_pool_cards "
                '(pool,version,exchange,code,name,"group",stage,thesis,falsifier,rank,priority_tier,'
                "watch_metric,watch_direction) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    pool,
                    version,
                    card["exchange"],
                    card["code"],
                    card["name"],
                    card["group"],
                    card["stage"],
                    card.get("thesis"),
                    card.get("falsifier"),
                    card.get("rank"),
                    card.get("priority_tier"),
                    card.get("watch_metric"),
                    card.get("watch_direction"),
                ),
            )
        from .research_schema import link_pool

        link_pool(conn, pool, version, stamp, confirmation)
        audit.record(
            conn,
            actor=Actor("local"),
            action="research.pool_import",
            subject_type="research_pool",
            subject_id=receipt,
            occurred_at=stamp,
            detail=dict(pool=pool, version=version, members=len(doc["members"])),
        )
    return "imported"


def queue(conn, cutoff):
    stamp = utc_instant(cutoff.isoformat())
    if not stamp:
        raise ValueError("cutoff requires timezone")
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='research_pool_versions'").fetchone():
        return []
    ranked = "rank" in {row["name"] for row in conn.execute("PRAGMA table_info(research_pool_cards)")}
    register_utc_clock(conn)
    priority_order = "c.rank IS NULL,c.rank," if ranked else ""
    return [
        dict(row)
        for row in conn.execute(
            f"""
        WITH visible AS (
            SELECT pool, MAX(version) AS version FROM research_pool_versions
            WHERE utc_instant(recorded_at) <= ? GROUP BY pool
        )
        SELECT c.*, v.source,v.recorded_at,v.receipt FROM visible
        JOIN research_pool_versions v USING(pool,version)
        JOIN research_pool_cards c USING(pool,version)
        ORDER BY c.pool,{priority_order}c.stage,c.exchange,c.code""",
            (stamp,),
        )
    ]


def review_mapping(conn, doc, receipt, now):
    """Use the original receipt on disk, and bind the CLI's new review to resolved heads."""
    from .company_registry import mappings
    from .research_store import Book, digest

    b = Book(conn, now)
    by_key = {(m["exchange"], m["code"]): m for m in mappings(b, b.at, True)}
    proposed = []
    for c in doc["members"]:
        m = by_key.get((c["exchange"], c["code"]))
        company = b.get("company", m["company_id"]) if m else None
        proposed.append(
            dict(
                code=c["code"],
                exchange=c["exchange"],
                mapping=m and m["mapping_ref"],
                company=company and company["ref"],
                name_conflict=bool(company and company["data"]["name"] != c["name"]),
                status=m["status"] if m else "new_unverified",
            )
        )
    return digest([1, b.store, receipt, proposed]), proposed
