"""Immutable research versions, indexed dependency graph and point-in-time reads."""

import hashlib
import json
import os
import re
import tempfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from .app.calendar import utc_instant
from .cockpit_history import SHANGHAI


def stamp(value):
    if isinstance(value, datetime):
        value = value.isoformat()
    result = utc_instant(value) if isinstance(value, str) else None
    if not result:
        raise ValueError("timestamp with UTC offset required")
    return result


def cutoff(value, now):
    if isinstance(value, str) and len(value) == 10:
        day = date.fromisoformat(value)
        value = datetime.combine(day, datetime.max.time(), SHANGHAI)
        if day == now.astimezone(SHANGHAI).date():
            value = now
    t = stamp(now if value is None else value)
    if t > stamp(now):
        raise ValueError("cutoff_violation")
    return t


def text(obj, key):
    v = obj.get(key)
    if not isinstance(v, str) or not v.strip() or len(v) > 16384:
        raise ValueError(f"invalid_input: {key}")
    return v


def amount(v):
    if not isinstance(v, str) or not re.fullmatch(r"-?[0-9]{1,30}(?:\.[0-9]{1,18})?", v):
        raise ValueError("bounded decimal string required")
    return Decimal(v)


def dec(v):
    raw = format(v, "f")
    return (raw.rstrip("0").rstrip(".") if "." in raw else raw) if v else "0"


def encode(v):
    return json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(v):
    return hashlib.sha256(v if isinstance(v, bytes) else encode(v).encode()).hexdigest()


def canonical(obj, field=None):
    """Preserve reported precision. Only normalize typed business scalars."""
    if isinstance(obj, list):
        return [canonical(v, field) for v in obj]
    if isinstance(obj, dict):
        if field == "values":
            return obj
        return {k: canonical(v, k) for k, v in obj.items()}
    if isinstance(obj, float):
        raise ValueError("use decimal strings")
    if isinstance(obj, str):
        if field in ("amount", "rate", "price", "fcff", "wacc", "g", "multiplier", "threshold"):
            return dec(amount(obj))
        if (
            field
            in (
                "quote_at",
                "rate_at",
                "published_at",
                "formed_at",
                "known_at",
                "as_of",
                "valuation_at",
                "valid_from",
                "valid_to",
                "coverage_until",
            )
            and len(obj) > 10
        ):
            return stamp(obj)
    return obj


def library(conn):
    return conn.execute("SELECT store_id FROM research_store WHERE singleton=1").fetchone()[0]


def archive_original(directory, data, suffix):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = directory / (digest(data) + suffix)
    with tempfile.NamedTemporaryFile(dir=directory) as temp:
        temp.write(data)
        temp.flush()
        os.fsync(temp.fileno())
        try:
            os.link(temp.name, target)
        except FileExistsError:
            if target.is_symlink() or target.read_bytes() != data:
                raise ValueError("archived content differs from its digest") from None


def archive(conn):
    return Path(conn.execute("pragma database_list").fetchone()[2] + ".originals")


def original(conn, sha):
    if not re.fullmatch("[a-f0-9]{64}", sha):
        raise ValueError("invalid hash")
    f = archive(conn) / sha
    if f.is_symlink() or not f.is_file() or digest(f.read_bytes()) != sha:
        raise ValueError("missing_or_corrupt_original")
    return f


def refs(obj):
    if isinstance(obj, list):
        for v in obj:
            yield from refs(v)
    if isinstance(obj, dict):
        if set(obj) == {"store_id", "object_type", "object_id", "version", "content_hash"}:
            yield obj
        else:
            for v in obj.values():
                yield from refs(v)


def unpack(row, store):
    ref = dict(
        store_id=store,
        object_type=row["kind"],
        object_id=row["oid"],
        version=row["version"],
        content_hash=row["hash"],
    )
    data = json.loads(row["body"])
    if digest(data) != row["hash"]:
        raise ValueError("research content mismatch")
    return dict(ref=ref, data=data, recorded_at=row["recorded_at"])


class Book:
    def __init__(self, conn, at):
        self.conn = conn
        self.at = stamp(at)
        self.store = library(conn)
        self.verified_bytes = set()

    def rows(self, kind, company=None, history=False):
        sql = "SELECT * FROM research_versions WHERE kind=? AND recorded_at<=?"
        args = [kind, self.at]
        if company is not None:
            sql += " AND company_id=?"
            args.append(company)
        if not history:
            sql += " AND NOT EXISTS(SELECT 1 FROM research_versions n WHERE n.kind=? AND n.oid=research_versions.oid AND n.version>research_versions.version AND n.recorded_at<=?)"
            args.extend([kind, self.at])
        return [unpack(r, self.store) for r in self.conn.execute(sql + " ORDER BY recorded_at,seq", args)]

    def get(self, kind, oid, required=True):
        r = self.conn.execute(
            "SELECT * FROM research_versions WHERE kind=? AND oid=? AND recorded_at<=? ORDER BY version DESC LIMIT 1",
            (kind, oid, self.at),
        ).fetchone()
        if not r and required:
            raise ValueError(f"missing {kind} at cutoff")
        return unpack(r, self.store) if r else None

    def exact(self, ref):
        if self.store != ref["store_id"]:
            raise ValueError("wrong research store")
        r = self.conn.execute(
            "SELECT * FROM research_versions WHERE kind=? AND oid=? AND version=? AND hash=? AND recorded_at<=?",
            (ref["object_type"], ref["object_id"], ref["version"], ref["content_hash"], self.at),
        ).fetchone()
        if not r:
            raise ValueError("broken version reference")
        return unpack(r, self.store)

    def current(self, ref):
        head = self.get(ref["object_type"], ref["object_id"], False)
        return head is not None and head["ref"] == ref

    def add(self, kind, body, oid=None):
        oid = oid or uuid4().hex
        if self.conn.execute(
            "SELECT 1 FROM research_versions WHERE kind=? AND oid=? AND recorded_at>?", (kind, oid, self.at)
        ).fetchone():
            raise ValueError("version_conflict: clock reversed")
        prev = self.get(kind, oid, False)
        v = prev["ref"]["version"] + 1 if prev else 1
        key = (kind, oid, v)
        for r in {encode(x): x for x in refs(body)}.values():
            if r["store_id"] == self.store and r["object_type"] not in (
                "ledger_snapshot",
                "risk_rule",
                "document",
            ):
                self.exact(r)
                self.conn.execute(
                    "INSERT INTO research_links VALUES(?,?,?,?,?,?,?)",
                    (*key, r["object_type"], r["object_id"], r["version"], r["content_hash"]),
                )
        self.conn.execute(
            """INSERT INTO research_versions(kind,oid,version,recorded_at,company_id,security_id,body,hash)
                             VALUES (?,?,?,?,?,?,?,?)""",
            (*key, self.at, body.get("company_id"), body.get("security_id"), encode(body), digest(body)),
        )
        return self.get(kind, oid)["ref"]

    def decision(self, ref):
        row = self.get("verification", digest(ref), False)
        if not row:
            return "unverified", None
        return row["data"]["outcome"], row["ref"]

    def approved(self, ref):
        outcome, decision = self.decision(ref)
        if outcome != "verified" or not self.current(ref):
            raise ValueError("evidence_unverified")
        return dict(subject_ref=ref, verification_ref=decision)
