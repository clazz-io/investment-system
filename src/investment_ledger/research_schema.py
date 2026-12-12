"""Schema 7, including previously optional M1 and M4 tables."""

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from uuid import uuid4

from .app import audit
from .research_store import Book, digest, stamp

LEGACY = (
    """CREATE TABLE IF NOT EXISTS research_pool_versions (
            pool TEXT NOT NULL, version INTEGER NOT NULL, source TEXT NOT NULL,
            recorded_at TEXT NOT NULL, receipt TEXT NOT NULL, PRIMARY KEY(pool,version))""",
    """CREATE TABLE IF NOT EXISTS research_pool_cards (
            pool TEXT NOT NULL, version INTEGER NOT NULL, exchange TEXT NOT NULL, code TEXT NOT NULL,
            name TEXT NOT NULL, "group" TEXT NOT NULL, stage TEXT NOT NULL, thesis TEXT, falsifier TEXT,
            rank INTEGER, priority_tier TEXT, watch_metric TEXT, watch_direction TEXT,
            PRIMARY KEY(pool,version,exchange,code),
            FOREIGN KEY(pool,version) REFERENCES research_pool_versions(pool,version))""",
    """CREATE TABLE IF NOT EXISTS research_inbox(
        source TEXT, event_id TEXT, digest TEXT NOT NULL, original TEXT NOT NULL,
        published_at TEXT NOT NULL, received_at TEXT NOT NULL, PRIMARY KEY(source,event_id))""",
    """CREATE TABLE IF NOT EXISTS research_review_items(
        id TEXT PRIMARY KEY, source TEXT NOT NULL, event_id TEXT NOT NULL, card_json TEXT NOT NULL,
        evidence_json TEXT NOT NULL, created_at TEXT NOT NULL,
        FOREIGN KEY(source,event_id) REFERENCES research_inbox(source,event_id))""",
    """CREATE TABLE IF NOT EXISTS research_review_decisions(
        item_id TEXT PRIMARY KEY REFERENCES research_review_items(id), outcome TEXT NOT NULL,
        note TEXT NOT NULL, reviewed_at TEXT NOT NULL, actor TEXT NOT NULL)""",
)

DDL = LEGACY + (
    """CREATE TABLE IF NOT EXISTS research_store(
 singleton INTEGER PRIMARY KEY CHECK(singleton=1),store_id TEXT NOT NULL UNIQUE,created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS research_versions(
 seq INTEGER PRIMARY KEY, kind TEXT NOT NULL, oid TEXT NOT NULL, version INTEGER NOT NULL CHECK(version>=1),
 recorded_at TEXT NOT NULL, company_id TEXT, security_id TEXT, body TEXT NOT NULL CHECK(json_valid(body)),
 hash TEXT NOT NULL CHECK(length(hash)=64), UNIQUE(kind,oid,version), UNIQUE(kind,oid,version,hash))""",
    """CREATE INDEX IF NOT EXISTS research_visible ON research_versions(kind,company_id,recorded_at,security_id)""",
    """CREATE TABLE IF NOT EXISTS research_links(
 kind TEXT NOT NULL, oid TEXT NOT NULL,version INTEGER NOT NULL,
 child_type TEXT NOT NULL, child_id TEXT NOT NULL,child_version INTEGER NOT NULL,child_hash TEXT NOT NULL,
 PRIMARY KEY(kind,oid,version,child_type,child_id,child_version),
 FOREIGN KEY(kind,oid,version) REFERENCES research_versions(kind,oid,version) DEFERRABLE INITIALLY DEFERRED,
 FOREIGN KEY(child_type,child_id,child_version,child_hash) REFERENCES research_versions(kind,oid,version,hash))""",
    """CREATE TABLE IF NOT EXISTS research_members(
 pool TEXT NOT NULL,version INTEGER NOT NULL,exchange TEXT NOT NULL,code TEXT NOT NULL,
 security_id TEXT NOT NULL, stage TEXT NOT NULL, thesis_id TEXT, thesis_version INTEGER, recorded_at TEXT NOT NULL,
 PRIMARY KEY(pool,version,security_id), FOREIGN KEY(pool,version,exchange,code) REFERENCES research_pool_cards(pool,version,exchange,code))""",
    """CREATE TABLE IF NOT EXISTS research_pool_seals(
 pool TEXT NOT NULL, version INTEGER NOT NULL,hash TEXT NOT NULL,confirmation TEXT,PRIMARY KEY(pool,version),
 FOREIGN KEY(pool,version) REFERENCES research_pool_versions(pool,version))""",
    """CREATE TABLE IF NOT EXISTS research_receipts(
 scope TEXT NOT NULL,command TEXT NOT NULL,key TEXT NOT NULL,request_hash TEXT NOT NULL,
 result TEXT NOT NULL CHECK(json_valid(result)), audit_id TEXT NOT NULL REFERENCES audit_log(audit_id),
 PRIMARY KEY(scope,command,key))""",
)
TABLES = tuple(x.split()[5].split("(")[0] for x in DDL if x.startswith("CREATE TABLE"))
COLUMNS = tuple(
    (
        "research_pool_cards",
        k,
        f"ALTER TABLE research_pool_cards ADD COLUMN {k} " + ("INTEGER" if k == "rank" else "TEXT"),
    )
    for k in ("rank", "priority_tier", "watch_metric", "watch_direction")
)
TRIGGERS = (
    tuple(
        f"""CREATE TRIGGER IF NOT EXISTS protect_{t}_{op} BEFORE {op} ON {t}
 BEGIN SELECT RAISE(ABORT,'research history is append-only'); END"""
        for t in TABLES
        for op in ("UPDATE", "DELETE")
    )
    + tuple(
        f"""CREATE TRIGGER IF NOT EXISTS seal_{t} BEFORE INSERT ON {t}
 WHEN EXISTS(SELECT 1 FROM research_pool_seals WHERE pool=new.pool AND version=new.version)
 BEGIN SELECT RAISE(ABORT,'sealed pool'); END"""
        for t in ("research_pool_cards", "research_members")
    )
    + (
        """CREATE TRIGGER IF NOT EXISTS check_next_version BEFORE INSERT ON research_versions
 WHEN NEW.version != (SELECT coalesce(max(version),0)+1 FROM research_versions WHERE kind=NEW.kind AND oid=NEW.oid)
   OR EXISTS(SELECT 1 FROM research_versions WHERE kind=NEW.kind AND oid=NEW.oid AND recorded_at>NEW.recorded_at)
 BEGIN SELECT RAISE(ABORT,'invalid version sequence'); END""",
        """CREATE TRIGGER IF NOT EXISTS seal_references BEFORE INSERT ON research_links
 WHEN EXISTS(SELECT 1 FROM research_versions WHERE kind=new.kind AND oid=new.oid AND version=new.version)
 BEGIN SELECT RAISE(ABORT,'sealed version'); END""",
    )
)


def checksum():
    return digest([DDL, COLUMNS, TRIGGERS])


def shape():
    with closing(sqlite3.connect(":memory:")) as tmp:
        for sql in DDL:
            tmp.execute(sql)
        return {t: {(r[1], r[2], r[5]) for r in tmp.execute(f"pragma table_info({t})")} for t in TABLES}


SHAPE = shape()


def structural(conn):
    errors = []
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('index','trigger')")}
    for name in ["research_visible", *(t.split()[5] for t in TRIGGERS)]:
        if name not in names:
            errors.append("missing " + name)
    for t, cols in SHAPE.items():
        if cols != {(r[1], r[2], r[5]) for r in conn.execute(f"pragma table_info({t})")}:
            errors.append("unexpected research schema: " + t)
    if not errors and conn.execute("select 1 from schema_migrations where version=7").fetchone():
        if not conn.execute("select 1 from research_store").fetchone():
            errors.append("missing research store identity")
    return errors


def pool_hash(conn, pool, v):
    return digest(
        [
            [
                dict(r)
                for r in conn.execute(
                    f"SELECT * FROM {t} WHERE pool=? AND version=? ORDER BY rowid", (pool, v)
                )
            ]
            for t in ("research_pool_versions", "research_pool_cards", "research_members")
        ]
    )


def link_pool(conn, pool, v, at, confirmation=None):
    from .company_registry import mappings
    from .opportunities import security

    book = Book(conn, at)
    active = {(d["exchange"], d["code"]): d for d in mappings(book, at, provisional=True)}
    for row in conn.execute("SELECT * FROM research_pool_cards WHERE pool=? AND version=?", (pool, v)):
        c = dict(row)
        ex, code = security(c)
        m = active.get((ex, code))
        if m is None:
            company = book.add("company", dict(name=c["name"], status="unverified"))["object_id"]
            sec = uuid4().hex
            m = dict(
                company_id=company,
                security_id=sec,
                exchange=ex,
                code=code,
                valid_from=at,
                valid_to=None,
                status="unverified",
            )
            book.add("security_mapping", m)
            active[ex, code] = m
        cid = m["company_id"]
        related = book.rows("thesis", cid)
        thesis = None
        if c["thesis"] or c["falsifier"]:
            draft = dict(
                company_id=cid,
                headline=c["thesis"],
                falsifier=c["falsifier"],
                status="draft",
                watch_metric=c["watch_metric"],
                watch_direction=c["watch_direction"],
            )
            thesis = next((r["ref"] for r in related if r["data"] == draft), None)
            if not thesis:
                thesis = book.add("thesis", draft)
                if related:
                    book.add(
                        "migration_issue",
                        dict(company_id=cid, kind="multiple_theses", source=[pool, v], draft=thesis),
                    )
        if book.get("company", cid)["data"]["name"] != c["name"]:
            book.add(
                "migration_issue",
                dict(company_id=cid, kind="name_conflict", source=[pool, v], name=c["name"]),
            )
        stage = {"draft": "discovery", "review": "candidate_review"}.get(c["stage"], c["stage"])
        conn.execute(
            "INSERT INTO research_members VALUES(?,?,?,?,?,?,?,?,?)",
            (
                pool,
                v,
                c["exchange"],
                c["code"],
                m["security_id"],
                stage,
                thesis and thesis["object_id"],
                thesis and thesis["version"],
                at,
            ),
        )
    conn.execute(
        "INSERT INTO research_pool_seals VALUES(?,?,?,?)", (pool, v, pool_hash(conn, pool, v), confirmation)
    )


def legacy_fingerprint(conn):
    """Compare the same five tables after optional columns have been added."""
    result = {}
    for table in TABLES[: len(LEGACY)]:
        result[table] = digest([tuple(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")])
    return result


def migrate(conn):
    errors = structural(conn)
    if errors:
        raise ValueError("; ".join(errors))
    before = legacy_fingerprint(conn)
    now = stamp(datetime.now(timezone.utc))
    conn.execute("INSERT OR IGNORE INTO research_store VALUES(1,?,?)", (uuid4().hex, now))
    from .company_registry import METRIC_DEFINITIONS, MODEL

    b = Book(conn, now)
    if not b.get("metric_definition", "annual", False):
        b.add("metric_definition", METRIC_DEFINITIONS, "annual")
    if not b.get("model", "fcff-rolling", False):
        b.add("model", MODEL, "fcff-rolling")
    for p in conn.execute(
        "SELECT * FROM research_pool_versions WHERE (pool,version) NOT IN (SELECT pool,version FROM research_pool_seals) ORDER BY recorded_at,version"
    ):
        link_pool(conn, p["pool"], p["version"], now)
    if (
        legacy_fingerprint(conn) != before
        or conn.execute("pragma foreign_key_check").fetchone()
        or not audit.verify(conn).ok
        or conn.execute("pragma integrity_check").fetchone()[0] != "ok"
    ):
        raise ValueError("invalid migrated database")
