"""Offline checks for schema upgrades and complete research recovery."""

import json
import re
from contextlib import closing
from datetime import datetime, timezone
from decimal import localcontext
from pathlib import Path

from . import db
from . import research_schema as schema
from .app import audit
from .app.queries.cockpit import context
from .app.uow import connect_readonly
from .company_registry import METRIC_DEFINITIONS, MODEL, validate_intervals
from .research_store import (
    Book,
    archive,
    digest,
    encode,
    original,
    refs,
    stamp,
    unpack,
)
from .valuation_records import calculate


def inspect_store(c):
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    version = db._schema_version(c)
    # Audit logging began in v3. An old ledger has no chain to verify.
    if "audit_log" in tables:
        audit_ok = audit.verify(c).ok
        audit_status = "verified" if audit_ok else "invalid"
    elif version in ("1", "2"):
        audit_ok, audit_status = None, "not_introduced"
    else:
        audit_ok, audit_status = False, "missing"
    info = {}
    for t in schema.TABLES:
        if t not in tables:
            continue
        cols = {r[1] for r in c.execute(f"pragma table_info({t})")}
        expected = {r[0] for r in schema.SHAPE[t]}
        optional = {r[1] for r in schema.COLUMNS if r[0] == t}
        keys = [r[1] for r in c.execute(f"pragma table_info({t})") if r[5]]
        rows = [tuple(r) for r in c.execute(f"SELECT * FROM {t} ORDER BY rowid")]
        info[t] = dict(
            count=len(rows),
            hash=digest(rows),
            unknown=sorted((cols - expected) | ((expected - cols) - optional)),
            primary_key=keys,
            duplicates=len(rows) - len({tuple(r) for r in c.execute(f"SELECT {','.join(keys)} FROM {t}")})
            if keys
            else None,
        )
    return dict(
        schema=version,
        tables=info,
        foreign_keys=len(c.execute("pragma foreign_key_check").fetchall()),
        triggers=sorted(r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='trigger'")),
        integrity=c.execute("pragma integrity_check").fetchone()[0],
        audit=audit_ok,
        audit_status=audit_status,
    )


def originals(c):
    hashes = set()
    if db._schema_version(c) in ("7", "8"):
        for (body,) in c.execute("SELECT body FROM research_versions WHERE kind='evidence'"):
            hashes.add(json.loads(body)["original_sha256"])
    for body, sha in c.execute("SELECT content_markdown,content_sha256 FROM documents"):
        try:
            card = json.loads(body)
        except ValueError:
            continue
        if isinstance(card, dict):
            for k in ("raw_sha256", "original_sha256", "table_image_sha256"):
                if card.get(k):
                    if digest(body.encode()) != sha or not re.fullmatch("[a-f0-9]{64}", card[k]):
                        raise ValueError("damaged document receipt")
                    hashes.add(card[k])
    return sorted(hashes)


def replay(book, row):
    d = row["data"]
    if d["result_hash"] != digest(d["result"]) or d["input_hash"] != digest(
        [d["manifest"], d["snapshots"]]
    ):
        raise ValueError("run digest mismatch")
    at = Book(book.conn, d["as_of"])
    if (
        at.get("model", "fcff-rolling")["data"] != MODEL
        or at.get("metric_definition", "annual")["data"] != METRIC_DEFINITIONS
    ):
        raise ValueError("model_version_unavailable")
    p = dict(d["request"])
    if "assumptions" in d["snapshots"]:
        p["assumptions"] = book.exact(d["snapshots"]["assumptions"])["data"]
    with localcontext() as ctx:
        ctx.prec = 64
        policy = d["manifest"].get("dependency_policy", 1)
        if policy not in (1, 2):
            raise ValueError("model_version_unavailable")
        manifest, snapshots, result = calculate(at, p, legacy=policy == 1)
    if (
        manifest != d["manifest"]
        or result != d["result"]
        or {k: digest(v) for k, v in snapshots.items()}
        != {k: r["content_hash"] for k, r in d["snapshots"].items()}
    ):
        raise ValueError("historical replay mismatch")


def validate(c):
    report = inspect_store(c)
    for raw, sha in c.execute("SELECT original,digest FROM research_inbox"):
        if digest(json.dumps(json.loads(raw), sort_keys=True, ensure_ascii=False).encode()) != sha:
            raise ValueError("legacy event digest mismatch")
    if (
        report["foreign_keys"]
        or report["integrity"] != "ok"
        or not report["audit"]
        or db.validate_schema(c, expected_version="7" if report["schema"] == "7" else db.SCHEMA_VERSION)
    ):
        raise ValueError("schema, integrity, FK or audit failure")
    if report["schema"] == "8":
        from .broker_schema import verify
        verify(c)
    b = Book(c, datetime.now(timezone.utc))
    if (
        c.execute("SELECT checksum FROM schema_migrations WHERE version=7").fetchone()[0]
        != schema.checksum()
    ):
        raise ValueError("v7 migration checksum mismatch")
    prev = {}
    for r in c.execute("SELECT * FROM research_versions ORDER BY seq"):
        row = unpack(r, b.store)
        key = (r["kind"], r["oid"])
        v, t = prev.get(key, (0, ""))
        if v + 1 != r["version"] or t > r["recorded_at"] or stamp(r["recorded_at"]) != r["recorded_at"]:
            raise ValueError("version sequence")
        prev[key] = r["version"], r["recorded_at"]
        edges = {
            tuple(x)
            for x in c.execute(
                "SELECT child_type,child_id,child_version,child_hash FROM research_links WHERE kind=? AND oid=? AND version=?",
                (*key, r["version"]),
            )
        }
        required = {
            (a["object_type"], a["object_id"], a["version"], a["content_hash"])
            for a in refs(row["data"])
            if a["store_id"] == b.store
            and a["object_type"] not in ("document", "ledger_snapshot", "risk_rule")
        }
        for ref in refs(row["data"]):
            if ref["object_type"] == "document":
                d = c.execute(
                    "SELECT content_markdown,version FROM documents WHERE document_id=?",
                    (ref["object_id"],),
                ).fetchone()
                if (
                    not d
                    or ref["version"] != d["version"]
                    or digest(d["content_markdown"].encode()) != ref["content_hash"]
                ):
                    raise ValueError("broken document reference")
        if required != edges or any(r[k] != row["data"].get(k) for k in ("company_id", "security_id")):
            raise ValueError("broken dependency graph")
    for pool, v, h in c.execute(
        "SELECT pool,version,hash FROM research_pool_versions LEFT JOIN research_pool_seals USING(pool,version)"
    ):
        if h != schema.pool_hash(c, pool, v):
            raise ValueError("pool seal mismatch")
    for r in c.execute(
        "SELECT result,request_hash,detail_json FROM research_receipts JOIN audit_log USING(audit_id)"
    ):
        detail = json.loads(r["detail_json"])
        if detail != dict(request_hash=r["request_hash"], receipt_hash=digest(json.loads(r["result"]))):
            raise ValueError("receipt mismatch")
    validate_intervals([r["data"] for r in b.rows("security_mapping")])
    for h in originals(c):
        original(c, h)
    runs = b.rows("run")
    for run in runs:
        replay(b, run)
    reviews = []
    for r in b.rows("portfolio"):
        d = r["data"]
        if d["snapshot_ref"] and digest(d["snapshot_data"]) != d["snapshot_ref"]["content_hash"]:
            raise ValueError("ledger snapshot mismatch")
        if d["risk_rule_ref"] and digest(d["frozen_rule"].encode()) != d["risk_rule_ref"]["content_hash"]:
            raise ValueError("risk rule mismatch")
        reviews.append(context(b, r["ref"]["object_id"])["context_hash"])
    return dict(status="ok", store=b.store, runs=len(runs), contexts=reviews, versions=len(prev))


def file_hash(path):
    from hashlib import file_digest

    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def inspect_store_source(source):
    with closing(connect_readonly(source)) as c:
        c.execute("BEGIN")
        return inspect_store(c)


def bundle(source, root, backup, extra=None):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    target = root / "snapshot.sqlite3"
    backup(source, target)
    with closing(connect_readonly(target)) as c:
        before = inspect_store(c)
        if before != inspect_store_source(source):
            raise ValueError("research state changed during backup")
        if before["foreign_keys"] or not before["audit"] or before["integrity"] != "ok":
            raise ValueError("snapshot validation failed")
        if before["schema"] not in ("6", "7", "8"):
            raise ValueError("expected v6, v7 or v8")
        sha = originals(c)
        dest = archive(c)
        dest.mkdir(mode=0o700)
        for h in sha:
            src = Path(str(source) + ".originals") / h
            if not src.is_file() and extra:
                src = next(
                    (
                        f
                        for f in extra.rglob("*")
                        if f.is_file() and not f.is_symlink() and file_hash(f) == h
                    ),
                    src,
                )
            if src.is_symlink() or not src.is_file() or file_hash(src) != h:
                raise ValueError("missing_or_corrupt_original " + h)
            (dest / h).write_bytes(src.read_bytes())
            original(c, h)
        result = validate(c) if before["schema"] in ("7", "8") else None
        rules = [dict(r) for r in c.execute("SELECT * FROM rule_versions ORDER BY rule_id")]
        manifest = dict(
            schema=before["schema"],
            snapshot_hash=file_hash(target),
            originals=sha,
            inspection=before,
            rules_hash=digest(rules),
            models=[MODEL] if result else [],
            metrics=[METRIC_DEFINITIONS] if result else [],
            store_id=result["store"] if result else None,
            replay=result,
            complete=True,
            created_at=stamp(datetime.now(timezone.utc)),
        )
        (root / "manifest.json").write_text(encode(manifest))


def restore(root, target, backup):
    from .research_pools import read_json

    m = read_json((root / "manifest.json").read_bytes(), 16 << 20)
    snap = root / "snapshot.sqlite3"
    if m["complete"] is not True or file_hash(snap) != m["snapshot_hash"]:
        raise ValueError("backup digest mismatch")
    with closing(connect_readonly(snap)) as c:
        # Earlier v6/v7 manifests only encoded the boolean audit result.
        if "audit_status" not in m["inspection"] and m["inspection"].get("audit") is True:
            m["inspection"]["audit_status"] = "verified"
        if (
            inspect_store(c) != m["inspection"]
            or originals(c) != m["originals"]
            or digest([dict(r) for r in c.execute("SELECT * FROM rule_versions ORDER BY rule_id")])
            != m["rules_hash"]
        ):
            raise ValueError("snapshot manifest mismatch")
        for h in originals(c):
            original(c, h)
        if m["schema"] in ("7", "8") and (
            m["models"] != [MODEL]
            or m.get("metrics") != [METRIC_DEFINITIONS]
            or m.get("store_id") != m["replay"]["store"]
            or validate(c) != m["replay"]
        ):
            raise ValueError("model_version_unavailable or replay mismatch")
        dest = Path(str(target) + ".originals")
        if target.exists() or target.is_symlink() or dest.exists():
            raise ValueError("restore requires a new target")
        dest.mkdir(mode=0o700, parents=True)
        for h in originals(c):
            (dest / h).write_bytes(original(c, h).read_bytes())
    backup(snap, target)
    with closing(connect_readonly(target)) as c:
        if inspect_store(c) != m["inspection"] or m["schema"] in ("7", "8") and validate(c) != m["replay"]:
            raise ValueError("restored data mismatch")
        for h in originals(c):
            original(c, h)
