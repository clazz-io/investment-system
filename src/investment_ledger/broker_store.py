"""Two-step, serialized broker imports. Neither publication nor a retry mutates old versions."""

from __future__ import annotations

from contextlib import closing, nullcontext
from datetime import datetime, timezone

from . import broker_schema
from .app import audit
from .app.ports import Actor
from .app.uow import connect_readonly, write_unit
from .broker_projection import project, rows
from .broker_research import BrokerResearch
from .broker_scalars import instant, integer
from .research_pools import read_json
from .research_store import digest, encode, stamp


def _read(conn, row):
    if broker_schema.receipt(conn, row["raw_metadata"], row["raw_csv"], row["body"]) != row["receipt"]:
        raise ValueError("broker statement digest mismatch")
    if not conn.execute(
        "SELECT 1 FROM audit_log WHERE action='broker.confirm' AND subject_id=?", (row["receipt"],)
    ).fetchone():
        raise ValueError("missing broker confirmation")
    doc = read_json(row["body"], 4 << 20)
    if (doc["producer"], doc["scope"], doc["revision"], doc["snapshotId"]) != (
        row["producer"],
        row["scope"],
        str(row["revision"]),
        row["snapshot_id"],
    ):
        raise ValueError("broker revision scope mismatch")
    return doc


def fetch(conn, producer, scope, revision):
    broker_schema.validate(conn)
    result = conn.execute(
        "SELECT * FROM broker_statements WHERE producer=? AND scope=? AND revision=?",
        (producer, scope, revision),
    ).fetchone()
    if not result:
        raise ValueError("unknown account scope or revision")
    return _read(conn, result)


def _keys(doc):
    return {a["id"] for a in doc["accounts"]}


def _identities(doc):
    return {
        p["securityId"]: (p["exchange"], p["symbol"], p["currency"], p["issuerId"], p["shareClass"])
        for a in doc["accounts"]
        for p in a["positions"]
    }


def _check_head(conn, doc):
    scope = (doc["producer"], doc["scope"])
    head = conn.execute(
        "SELECT * FROM broker_statements WHERE producer=? AND scope=? ORDER BY revision DESC LIMIT 1",
        scope,
    ).fetchone()
    expected = head["revision"] + 1 if head else 1
    if expected != int(doc["revision"]):
        raise ValueError("non-contiguous broker revision")
    if not head:
        if any(a["flowFen"] is not None or a["fxEffectFen"] is not None for a in doc["accounts"]):
            raise ValueError("no prior snapshot for interval flow")
        return
    latest = _read(conn, head)
    if latest["demo"] != doc["demo"]:
        raise ValueError("cannot mix demo and formal snapshots")
    if _keys(latest) != _keys(doc):
        raise ValueError("changed account set requires a new scope")
    if instant(latest["asOf"]) > instant(doc["asOf"]) or instant(latest["knownAt"]) > instant(doc["knownAt"]):
        raise ValueError("observation time went backwards")
    previous_accounts = {account["id"]: account for account in latest["accounts"]}
    for account in doc["accounts"]:
        if "marketPnlFen" not in account:
            continue
        prior = previous_accounts[account["id"]]
        if prior["gaps"] or prior["netFen"] is None:
            raise ValueError("unverified market attribution opening")
        movement = integer(account["netFen"]) - integer(prior["netFen"])
        explained = (
            integer(account["flowFen"])
            + integer(account["fxEffectFen"])
            + sum(integer(value) for value in account["marketPnlFen"].values())
        )
        if movement != explained:
            raise ValueError("market attribution does not reconcile")
    current = _identities(doc)
    for row in conn.execute("SELECT * FROM broker_statements WHERE producer=? AND scope=?", scope):
        prior = _read(conn, row)
        if prior["fxVersion"] == doc["fxVersion"] and prior["fx"] != doc["fx"]:
            raise ValueError("FX version conflict")
        previous = _identities(prior)
        if any(previous[k] != current[k] for k in previous.keys() & current.keys()):
            raise ValueError("conflicting listing binding")


def import_statement(conn, raw_meta, raw_csv, *, research=None, confirm=None):
    """Pass a query-only connection on preview. Never initialize a DB as a side effect."""
    meta = read_json(raw_meta)
    data = rows(raw_csv, meta.get("columns"))
    revision = integer(meta["revision"], False)
    if not 1 <= revision < 2**63:
        raise ValueError("bad revision")
    if confirm is None and not conn.in_transaction:
        raise ValueError("preview requires a pinned read transaction")
    with write_unit(conn) if confirm is not None else nullcontext():
        broker_schema.validate(conn)
        existing = conn.execute(
            """SELECT * FROM broker_statements WHERE producer=? AND scope=? AND (revision=? OR snapshot_id=?)""",
            (meta["producer"], meta["scope"], revision, meta["snapshotId"]),
        ).fetchone()
        if existing:
            if existing["raw_metadata"] != raw_meta or existing["raw_csv"] != raw_csv:
                raise ValueError("snapshot id or revision conflict")
            if confirm is not None and confirm != existing["receipt"]:
                raise ValueError("invalid confirmation")
            return _read(conn, existing), existing["receipt"], "replayed"
        with closing(connect_readonly(research)) if research else nullcontext() as book:
            if book:
                book.execute("BEGIN")
            registry = BrokerResearch(book, meta["knownAt"]) if book else None
            body = project(meta, data, registry)
        _check_head(conn, body)
        raw = encode(body)
        if len(raw.encode()) > 4_100_000:
            raise ValueError("signed snapshot exceeds receiver capacity")
        receipt = broker_schema.receipt(conn, raw_meta, raw_csv, raw)
        if confirm is None:
            return body, receipt, "preview"
        if confirm != receipt:
            raise ValueError("statement, research or receipt changed; preview again")
        now = stamp(datetime.now(timezone.utc))
        conn.execute(
            """INSERT INTO broker_statements
               (producer,scope,revision,snapshot_id,recorded_at,receipt,raw_metadata,raw_csv,body)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                body["producer"],
                body["scope"],
                revision,
                body["snapshotId"],
                now,
                receipt,
                raw_meta,
                raw_csv,
                raw,
            ),
        )
        audit.record(
            conn,
            actor=Actor(),
            action="broker.confirm",
            subject_type="broker_statement",
            subject_id=receipt,
            occurred_at=now,
            detail=dict(bodyHash=digest(raw.encode()), revision=str(revision)),
        )
        return body, receipt, "confirmed"
