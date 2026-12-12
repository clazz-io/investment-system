"""Register a reviewed extraction from one explicitly supplied public filing."""

from datetime import date, timezone
import json

from ...company_products import KINDS, check_company_card
from ...grid import filing_key
from ...research_strategy import INDUSTRIES, matches_company
from ...ids import sha256_bytes, stable_id
from .. import audit
from ..ports import Actor
from ..uow import write_unit


def register_filing(conn, clock, card, raw, revision, reviewed):
    if not isinstance(card, dict):
        raise ValueError("expected a filing object")
    now = clock.now().astimezone(timezone.utc)
    if card.get("raw_sha256") != sha256_bytes(raw):
        raise ValueError("supplied file differs from the cited original")
    subject_type, subject_id = "company", card.get("symbol")
    if card.get("kind") == "indicator_review":
        from ...indicator_reviews import check_review

        key, card = check_review(card, raw, now)
        kind = namespace = "indicator_review"
        subject_type, subject_id = "segment", card["industry"] + "/" + card["segment"]
    elif card.get("kind") in KINDS:
        key = check_company_card(card, raw, now)
        kind = card["kind"]
        namespace = kind
    else:
        # Existing cards without a tag use the original grid filing contract.
        industry = card.get("industry", "grid")
        spec = INDUSTRIES.get(industry) if isinstance(industry, str) else None
        if spec is None or not spec.get("filing_kind"):
            raise ValueError("unsupported filing industry")
        symbol = card.get("symbol")
        if not matches_company(industry, symbol, INDUSTRIES):
            raise ValueError("company outside selected industry")
        if industry == "consumer":
            segment_id = card.get("segment")
            segment = spec["segments"].get(segment_id) if isinstance(segment_id, str) else None
            target = (segment or {}).get("targets", {}).get(symbol)
            if target is None or card.get("product") != target["product"]:
                raise ValueError("company or product outside selected segment")
        key = filing_key(card, consumer=industry == "consumer")
        source_date = date.fromisoformat(card["source_url"].split("/")[-2])
        if not date.fromisoformat(card["period_end"]) <= source_date <= now.date():
            raise ValueError("invalid filing period or future publication date")
        if not raw.startswith(b"%PDF-"):
            raise ValueError("supplied public PDF differs from the cited original")
        kind = spec["filing_kind"]
        namespace = industry
    if type(revision) is not int or revision < 0:
        raise ValueError("invalid filing revision")
    # A receipt must stay recoverable even if the input file is later moved.
    # A transaction failure can leave an unreferenced, content-addressed file.
    from ...research_store import archive, archive_original

    if conn.execute("pragma database_list").fetchone()[2]:
        archive_original(archive(conn), raw, "")
    payload = dict(card, verification_status="verified" if reviewed else "unverified")
    body = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    digest = sha256_bytes(body.encode())
    actor = Actor("research-filing")
    with write_unit(conn):
        rows = conn.execute(
            "SELECT version, content_sha256 FROM documents WHERE kind=? "
            "AND document_key=? ORDER BY version DESC",
            (kind, key),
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
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    stable_id(namespace, key, revision, digest),
                    kind,
                    key,
                    revision,
                    body,
                    digest,
                    now.isoformat(),
                    actor.name,
                    subject_type,
                    subject_id,
                ),
            )
        audit.record(
            conn,
            actor=actor,
            action="research.filing",
            subject_type=subject_type,
            subject_id=subject_id,
            occurred_at=now.isoformat(),
            detail=dict(key=key, revision=revision, content_sha256=digest),
        )
    return dict(
        key=key,
        inserted=int(not existing),
        revision=revision,
        verification_status=payload["verification_status"],
    )
