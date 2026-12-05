"""Atomically register an official release receipt, observation and audit entry."""

import json
from urllib.error import HTTPError
from zoneinfo import ZoneInfo
from datetime import datetime, timezone

from .. import audit
from ..ports import Actor
from ..uow import write_unit
from ...ids import sha256_bytes, stable_id
from ...macro_data import ingest_observations
from ...macro_models import load_research_registry
from ...research_sources import parse_release


class VintageConflict(ValueError):
    pass


def import_release(
    conn,
    clock,
    sid,
    url,
    data,
    *,
    revision=0,
    verified=False,
    dry_run=False,
    network=False,
    reviewed_table=None,
):
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise ValueError("revision must be a nonnegative integer")
    if reviewed_table and not verified:
        raise ValueError("image transcription requires review")
    fact = parse_release(sid, url, data, reviewed_table=reviewed_table)
    received = clock.now().astimezone(timezone.utc)
    published = fact["published_at"]
    if (
        published
        and datetime.fromisoformat(published) > received
        or fact["period_end"] > received.astimezone(ZoneInfo("Asia/Shanghai")).date().isoformat()
    ):
        raise ValueError("release cannot be known in the future")
    definition = load_research_registry().definitions[sid]
    key = f"{sid}/{fact['period_end']}"
    digest = sha256_bytes(data)
    status = "verified" if verified else "unverified"
    receipt = dict(
        **fact,
        series_id=sid,
        source_url=url,
        raw_sha256=digest,
        revision=revision,
        verification_status=status,
        unit=definition.unit,
        adapter_version="official-html-v1",
    )
    body = json.dumps(receipt, ensure_ascii=False, sort_keys=True)
    body_hash = sha256_bytes(body.encode())
    document_id = stable_id("release", key, revision, body_hash)

    def check_version():
        rows = conn.execute(
            "SELECT version, content_sha256, content_markdown FROM documents WHERE kind='research_release' "
            "AND document_key=? ORDER BY version DESC",
            (key,),
        ).fetchall()
        for row in rows:
            if row["version"] == revision:
                if row["content_sha256"] != body_hash:
                    # CMS pages can regenerate timestamps without changing the fact.
                    previous = json.loads(row["content_markdown"])
                    if dict(previous, raw_sha256=digest) == receipt:
                        return True
                    raise VintageConflict(
                        f"conflicting release {key} revision {revision}; review both originals"
                    )
                return True
        expected = rows[0]["version"] + 1 if rows else 0
        if revision != expected:
            raise ValueError(f"expected next revision {expected}")
        return False

    if dry_run:
        return dict(receipt, dry_run=True, duplicate=check_version(), inserted=0)
    actor = Actor("research-import")
    with write_unit(conn):
        duplicate = check_version()
        if not duplicate:
            now = received.isoformat()
            conn.execute(
                "INSERT INTO documents(document_id, kind, document_key, version, content_markdown, "
                "content_sha256, created_at, created_by, subject_type, subject_id) "
                "VALUES(?, 'research_release', ?, ?, ?, ?, ?, ?, 'series', ?)",
                (
                    document_id,
                    key,
                    revision,
                    body,
                    body_hash,
                    now,
                    "official-fetch" if network else "file-import",
                    sid,
                ),
            )
            record = dict(
                receipt,
                source_record_id=document_id,
                source_name=definition.source,
                published_at=published or now,
                known_at=now,
                verification_status=status if published else "unverified",
            )
            ingest_observations(conn, clock, actor, sid, [record], manage_transaction=False)
        if duplicate:
            document_id = conn.execute(
                "SELECT document_id FROM documents WHERE kind='research_release' "
                "AND document_key=? AND version=?",
                (key, revision),
            ).fetchone()[0]
        audit.record(
            conn,
            actor=actor,
            action="research.import",
            subject_type="series",
            subject_id=sid,
            occurred_at=received.isoformat(),
            detail=dict(
                document_id=document_id,
                status="success",
                source_url=url,
                raw_sha256=digest,
                period_end=fact["period_end"],
                revision=revision,
                duplicate=duplicate,
            ),
        )
    return dict(receipt, duplicate=duplicate, inserted=int(not duplicate))


def record_failure(conn, clock, sid, url, exc, digest=None):
    with write_unit(conn):
        audit.record(
            conn,
            actor=Actor("research-import"),
            action="research.failure",
            subject_type="series",
            subject_id=sid,
            occurred_at=clock.now().astimezone(timezone.utc).isoformat(),
            detail=dict(
                status="conflict" if isinstance(exc, VintageConflict) else "failed",
                source_url=url,
                http_status=exc.code if isinstance(exc, HTTPError) else None,
                reason=type(exc).__name__ if isinstance(exc, OSError) else str(exc),
                raw_sha256=digest,
            ),
        )
