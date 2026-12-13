"""SQLite v8: immutable native-currency statements, separate from legacy CNY execution tables."""

from .research_store import digest, library

TABLE = "broker_statements"
DDL = (
    """CREATE TABLE IF NOT EXISTS broker_statements (
    producer TEXT NOT NULL,
    scope TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision > 0),
    snapshot_id TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    receipt TEXT NOT NULL CHECK(length(receipt)=64),
    raw_metadata BLOB NOT NULL,
    raw_csv BLOB NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY(producer,scope,revision),
    UNIQUE(producer,scope,snapshot_id)
)""",
)
TRIGGERS = tuple(
    f"""CREATE TRIGGER IF NOT EXISTS broker_statements_no_{action}
    BEFORE {action} ON broker_statements
    BEGIN SELECT RAISE(ABORT,'immutable broker statement'); END"""
    for action in ("update", "delete")
) + (
    """CREATE TRIGGER IF NOT EXISTS broker_statements_sequence BEFORE INSERT ON broker_statements
    WHEN NEW.revision != 1 + coalesce((SELECT max(revision) FROM broker_statements
        WHERE producer=NEW.producer AND scope=NEW.scope),0)
        OR EXISTS(SELECT 1 FROM broker_statements WHERE producer=NEW.producer AND scope=NEW.scope
                  AND snapshot_id=NEW.snapshot_id)
    BEGIN SELECT RAISE(ABORT,'broker statement sequence'); END""",
)


def checksum():
    return digest([DDL, TRIGGERS])


def validate(conn):
    stamp = conn.execute("SELECT checksum FROM schema_migrations WHERE version=8").fetchone()
    ddl = {row[0] for row in conn.execute("SELECT sql FROM sqlite_master WHERE tbl_name=?", (TABLE,))}
    if (
        stamp is None
        or stamp[0] != checksum()
        or any(sql.replace(" IF NOT EXISTS", "") not in ddl for sql in DDL + TRIGGERS)
    ):
        raise ValueError("v8 broker schema mismatch")


def receipt(conn, metadata, csv, payload):
    return digest(
        ["broker-statement.v2", library(conn), digest(metadata), digest(csv), digest(payload.encode())]
    )


def verify(conn):
    from .research_pools import read_json

    validate(conn)
    audited = {r[0] for r in conn.execute("SELECT subject_id FROM audit_log WHERE action='broker.confirm'")}
    for row in conn.execute("SELECT * FROM broker_statements"):
        if row["receipt"] not in audited:
            raise ValueError("missing broker statement audit")
        doc = read_json(row["body"], 8 << 20)
        if receipt(conn, row["raw_metadata"], row["raw_csv"], row["body"]) != row["receipt"] or (
            row["producer"],
            row["scope"],
            str(row["revision"]),
            row["snapshot_id"],
        ) != (doc["producer"], doc["scope"], doc["revision"], doc["snapshotId"]):
            raise ValueError("broker statement receipt mismatch")
