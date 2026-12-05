"""Register a reviewed extraction from one explicitly supplied public filing."""

from datetime import date, timezone
import json

from ...grid import filing_key
from ...ids import sha256_bytes, stable_id
from .. import audit
from ..ports import Actor
from ..uow import write_unit


def register_filing(conn, clock, card, raw, revision, reviewed):
    key = filing_key(card)
    source_date = date.fromisoformat(card["source_url"].split("/")[-2])
    now = clock.now().astimezone(timezone.utc)
    if not date.fromisoformat(card["period_end"]) <= source_date <= now.date():
        raise ValueError("invalid filing period or future publication date")
    if not raw.startswith(b"%PDF-") or card.get("raw_sha256") != sha256_bytes(raw):
        raise ValueError("supplied public PDF differs from the cited original")
    if type(revision) is not int or revision < 0:
        raise ValueError("invalid filing revision")
    payload = dict(card, verification_status="verified" if reviewed else "unverified")
    body = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    digest = sha256_bytes(body.encode())
    actor = Actor("research-filing")
    with write_unit(conn):
        rows = conn.execute(
            "SELECT version, content_sha256 FROM documents WHERE kind='grid_filing' "
            "AND document_key=? ORDER BY version DESC",
            (key,),
        ).fetchall()
        existing = next((r for r in rows if r["version"] == revision), None)
        if existing and existing["content_sha256"] != digest:
            raise ValueError("filing conflict: review correction before appending next revision")
        if not existing:
            if revision != (rows[0]["version"] + 1 if rows else 0):
                raise ValueError("filing revision must be sequential")
            conn.execute(
                "INSERT INTO documents(document_id,kind,document_key,version,content_markdown,"
                "content_sha256,created_at,created_by,subject_type,subject_id) "
                "VALUES(?,'grid_filing',?,?,?,?,?,?,'company',?)",
                (
                    stable_id("grid", key, revision, digest),
                    key,
                    revision,
                    body,
                    digest,
                    now.isoformat(),
                    actor.name,
                    card["symbol"],
                ),
            )
        audit.record(
            conn,
            actor=actor,
            action="research.filing",
            subject_type="company",
            subject_id=card["symbol"],
            occurred_at=now.isoformat(),
            detail=dict(key=key, revision=revision, content_sha256=digest),
        )
    return dict(
        key=key,
        inserted=int(not existing),
        revision=revision,
        verification_status=payload["verification_status"],
    )
