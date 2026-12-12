"""Local evidence inbox; each source record and its review work commit together."""

import hashlib
import json
import re
from decimal import Decimal

from .app import audit
from .app.calendar import register_utc_clock
from .app.ports import Actor
from .app.uow import write_unit
from .db import validate_schema
from .opportunities import security, timestamp
from .research_pools import protect_history, queue, read_json


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def schema(conn):
    if validate_schema(conn):
        raise ValueError("initialize or migrate the ledger first")
    conn.execute("""CREATE TABLE IF NOT EXISTS research_inbox(
        source TEXT, event_id TEXT, digest TEXT NOT NULL, original TEXT NOT NULL,
        published_at TEXT NOT NULL, received_at TEXT NOT NULL, PRIMARY KEY(source,event_id))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS research_review_items(
        id TEXT PRIMARY KEY, source TEXT NOT NULL, event_id TEXT NOT NULL, card_json TEXT NOT NULL,
        evidence_json TEXT NOT NULL, created_at TEXT NOT NULL,
        FOREIGN KEY(source,event_id) REFERENCES research_inbox(source,event_id))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS research_review_decisions(
        item_id TEXT PRIMARY KEY REFERENCES research_review_items(id), outcome TEXT NOT NULL,
        note TEXT NOT NULL, reviewed_at TEXT NOT NULL, actor TEXT NOT NULL)""")
    protect_history(conn, "research_inbox", "research_review_items", "research_review_decisions")


def required(obj, field):
    val = obj.get(field)
    if not isinstance(val, str) or not val.strip():
        raise ValueError(f"expected nonempty {field}")
    return val


def changes(body):
    """Extract only explicit comparable pairs; other text remains available for human review."""
    found = []
    pattern = r"metric ([a-z][a-z0-9_]{0,63}) (\S+) (-?\d+(?:\.\d+)?) -> (-?\d+(?:\.\d+)?)"
    for line, text in enumerate(body.splitlines(), 1):
        if not text.startswith("metric "):
            continue
        match = re.fullmatch(pattern, text)
        if not match:
            raise ValueError(f"malformed metric at line {line}")
        metric, unit, old, new = match.groups()
        before, after = Decimal(old), Decimal(new)
        direction = "up" if after > before else "down" if after < before else "flat"
        found.append(
            dict(
                metric=metric,
                unit=unit,
                previous=old,
                current=new,
                direction=direction,
                line=line,
                excerpt=text,
            )
        )
    return found


def collect(conn, raw, clock):
    event = read_json(raw)
    if not isinstance(event, dict):
        raise ValueError("announcement must be an object")
    source, key, body = (required(event, k) for k in ("source", "event_id", "body"))
    published = timestamp(required(event, "published_at"))
    kind = event.get("kind")
    if kind not in ("filing", "industry", "announcement"):
        raise ValueError("unknown announcement kind")
    subject = security(event) if "exchange" in event or "code" in event else None
    theme = required(event, "theme") if "theme" in event else None
    if not subject and not theme:
        raise ValueError("security or explicit research pool theme required")
    locator = required(event, "locator")
    # The first nonblank line is retained verbatim with its original line number.
    line, quote = next((i, s) for i, s in enumerate(body.splitlines(), 1) if s.strip())
    facts = changes(body)
    canonical = json.dumps(event, sort_keys=True, ensure_ascii=False)
    with write_unit(conn):
        now = clock.now()
        received = timestamp(now.isoformat())
        if published > received:
            raise ValueError("future publication")
        schema(conn)
        old = conn.execute(
            "SELECT digest FROM research_inbox WHERE source=? AND event_id=?", (source, key)
        ).fetchone()
        if old:
            if old[0] != digest(canonical):
                raise ValueError("changed source record: supply a distinct revision identifier")
            return {"status": "duplicate", "created": 0}
        conn.execute(
            "INSERT INTO research_inbox VALUES (?,?,?,?,?,?)",
            (source, key, digest(canonical), raw, published, received),
        )
        created = 0
        for card in queue(conn, now):
            matches = []
            if subject == (card["exchange"], card["code"]):
                matches.append("security")
            if theme == card["pool"]:
                matches.append("pool_theme")
            if not matches:
                continue
            evidence = dict(
                kind=kind,
                matched_by=matches,
                locator=locator,
                line=line,
                excerpt=quote,
                published_at=published,
                received_at=received,
                original_sha256=digest(raw),
            )
            evidence["changes"] = facts
            evidence["hypothesis_hits"] = [
                f
                for f in facts
                if f["metric"] == card.get("watch_metric") and f["direction"] == card.get("watch_direction")
            ]
            item_id = digest(json.dumps([source, key, card["receipt"], card["exchange"], card["code"]]))
            conn.execute(
                "INSERT INTO research_review_items VALUES (?,?,?,?,?,?)",
                (item_id, source, key, json.dumps(card), json.dumps(evidence), received),
            )
            created += 1
        audit.record(
            conn,
            actor=Actor("research-collector"),
            action="research.collect",
            subject_type="announcement",
            subject_id=digest(canonical),
            occurred_at=received,
            detail={
                "source": source,
                "event_id": key,
                "original_sha256": digest(raw),
                "review_items": created,
            },
        )
    return dict(status="collected", created=created)


def refresh_events(conn, series, theme, clock):
    """Read the existing refresh ledger. An unseen late vintage remains eligible."""
    if not theme.strip():
        raise ValueError("explicit target pool theme required")
    cutoff = timestamp(clock.now().isoformat())
    # Anti-join by immutable observation identity, not a timestamp watermark:
    # late releases and revisions still get picked up on the next run.
    with write_unit(conn):
        schema(conn)
    register_utc_clock(conn)
    rows = conn.execute(
        """SELECT o.*,s.unit FROM analysis_observations o JOIN analysis_series s USING(series_id)
        WHERE o.series_id=?
        AND o.verification_status='verified'
        AND utc_instant(o.known_at)<=? AND utc_instant(o.published_at)<=? AND NOT EXISTS (
            SELECT 1 FROM research_inbox i WHERE i.source=o.source_name
            AND i.event_id=o.observation_id || '/' || ?)
        ORDER BY o.period_end,o.revision,o.observation_id""",
        (series, cutoff, cutoff, theme),
    ).fetchall()
    results = []
    for row in rows:
        event = dict(
            kind="industry",
            source=row["source_name"],
            event_id=row["observation_id"] + "/" + theme,
            published_at=row["published_at"],
            theme=theme,
            locator=row["source_record_id"],
            body=f"{series} {row['period_end']} revision {row['revision']} = {row['value']}",
            observation_sha256=row["content_sha256"],
            observation_known_at=row["known_at"],
        )
        previous = conn.execute(
            """SELECT period_end,value,source_record_id,content_sha256,verification_status
            FROM analysis_observations WHERE series_id=? AND period_end<?
            AND utc_instant(known_at)<=? AND utc_instant(published_at)<=?
            ORDER BY period_end DESC,revision DESC,utc_instant(known_at) DESC,observation_id DESC LIMIT 1""",
            (series, row["period_end"], timestamp(row["known_at"]), timestamp(row["known_at"])),
        ).fetchone()
        if previous and previous["verification_status"] == "verified":
            event["previous_available"] = dict(previous)
            metric = series.lower()
            if re.fullmatch("[a-z][a-z0-9_]{0,63}", metric) and re.fullmatch(r"\S+", row["unit"]):
                before, after = Decimal(previous["value"]), Decimal(row["value"])
                event["body"] += f"\nmetric {metric} {row['unit']} {before:f} -> {after:f}"
        results.append(collect(conn, json.dumps(event), clock))
    return results


def reviews(conn, cutoff):
    cutoff = timestamp(cutoff)
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='research_review_items'").fetchone():
        return []
    rows = conn.execute(
        """SELECT i.*, d.outcome,d.note,d.reviewed_at,d.actor FROM research_review_items i
        LEFT JOIN research_review_decisions d ON d.item_id=i.id AND d.reviewed_at<=?
        WHERE i.created_at<=? ORDER BY i.created_at,i.id""",
        (cutoff, cutoff),
    )
    return [
        dict(
            id=r["id"],
            source=r["source"],
            event_id=r["event_id"],
            card=json.loads(r["card_json"]),
            evidence=json.loads(r["evidence_json"]),
            outcome=r["outcome"] or "pending",
            note=r["note"],
            actor=r["actor"],
            reviewed_at=r["reviewed_at"],
        )
        for r in rows
    ]


def original(conn, item, cutoff):
    stamp = timestamp(cutoff)
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='research_review_items'").fetchone():
        raise ValueError("unknown review item at cutoff")
    row = conn.execute(
        """SELECT e.original,i.evidence_json FROM research_review_items i
        JOIN research_inbox e USING(source,event_id) WHERE i.id=? AND i.created_at<=?""",
        (item, stamp),
    ).fetchone()
    if not row:
        raise ValueError("unknown review item at cutoff")
    checksum = digest(row["original"])
    if json.loads(row["evidence_json"])["original_sha256"] != checksum:
        raise ValueError("stored original digest mismatch")
    return dict(sha256=checksum, original=row["original"])


def decide(conn, item, outcome, note, clock):
    if outcome not in ("acknowledged", "dismissed") or not note.strip():
        raise ValueError("outcome and nonempty review note required")
    with write_unit(conn):
        schema(conn)
        reviewed_at = timestamp(clock.now().isoformat())
        evidence = original(conn, item, reviewed_at)
        old = conn.execute(
            "SELECT outcome,note FROM research_review_decisions WHERE item_id=?", (item,)
        ).fetchone()
        if old:
            if tuple(old) != (outcome, note):
                raise ValueError("item already reviewed")
            return {"status": "already_reviewed"}
        conn.execute(
            "INSERT INTO research_review_decisions VALUES (?,?,?,?,?)",
            (item, outcome, note, reviewed_at, "local"),
        )
        audit.record(
            conn,
            actor=Actor("local"),
            action="research.review",
            subject_type="research_review_item",
            subject_id=item,
            occurred_at=reviewed_at,
            detail={"outcome": outcome, "note": note, "original_sha256": evidence["sha256"]},
        )
    return {"status": "reviewed"}
