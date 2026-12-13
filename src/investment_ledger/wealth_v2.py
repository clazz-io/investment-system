"""Preview, confirm and sign WealthOS source snapshots. No network or credentials in the DB."""

from __future__ import annotations

import argparse
import base64
import csv
import io
import os
import sqlite3
import tempfile
from contextlib import closing
from http.client import HTTPException
from pathlib import Path

from . import db
from .app.uow import connect_readonly
from .broker_gateway import Rejected, checked_envelope, request
from .broker_projection import COLUMNS
from .broker_store import fetch, import_statement
from .household_export import signing_key
from .research_store import encode


def envelope(body, key):
    raw = encode(body).encode()
    return dict(payload=base64.b64encode(raw).decode(), signature=base64.b64encode(key.sign(raw)).decode())


def output(path, raw):
    parent = path.parent.resolve()
    if (
        parent.stat().st_uid != os.getuid()
        or parent.stat().st_mode & 0o077
        or any((p / ".git").exists() for p in (parent, *parent.parents))
    ):
        raise ValueError("output requires an owner-only directory outside Git")
    with tempfile.NamedTemporaryFile(dir=parent, delete=False) as f:
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
            os.link(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def sample(kind):
    """Invented end-of-session observations for contract and transport tests."""
    golden, update = kind in {"golden", "markets"}, kind == "m2-update"
    version = "2" if update else "1"
    as_of = "2026-01-13T08:00:00Z"
    prior = "2026-01-12T21:00:00Z"
    fx = [
        {"from": ccy, "to": "CNY", "at": as_of, "source": "synthetic", "version": version, "rate": rate}
        for ccy, rate in ([("HKD", "0.9"), ("USD", "7")] if golden else [("USD", "8" if update else "7")])
    ]
    meta = dict(
        demo=True,
        producer="fixture",
        scope="family",
        snapshotId=kind,
        revision=version,
        fxVersion=version,
        asOf=as_of,
        knownAt="2026-01-13T08:05:00Z",
        statementDate="2026-01-13",
        evidence="synthetic",
        fx=fx,
        accounts=[
            dict(
                id="broker",
                name="合成账户",
                navFen="177500" if golden else "240000" if update else "230000",
                flowFen="0" if update else None,
                fxEffectFen="10000" if update else None,
            )
        ],
        calendar=[
            dict(exchange="NASDAQ", date="2026-01-12", close=prior, source="synthetic"),
            dict(exchange="NASDAQ", date="2026-01-13", close="2026-01-13T21:00:00Z", source="synthetic"),
            dict(exchange="HKEX", date="2026-01-13", close=as_of, source="synthetic"),
        ],
    )
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    common = dict(account="broker", evidence="synthetic")
    balances = (
        [("CNY", "20000", "0"), ("HKD", "5000", "0"), ("USD", "1000", "2000")]
        if golden
        else [("CNY", "160000", "0"), ("USD", "0", "0")]
    )
    for ccy, cash, debt in balances:
        writer.writerow(
            dict(common, kind="cash", currency=ccy, cashMinor=cash, debtMinor=debt, financing="separate")
        )
    if golden:
        writer.writerow(
            dict(
                common,
                kind="position",
                exchange="HKEX",
                symbol="00700.HK",
                issuerId="company-hk",
                currency="HKD",
                name="合成港股",
                shareClass="ORDINARY",
                quantity="10",
                price="100",
                costMinor="94000",
                valuedAt=as_of,
            )
        )
    writer.writerow(
        dict(
            common,
            kind="position",
            exchange="NASDAQ",
            symbol="AAPL",
            issuerId="company-us",
            currency="USD",
            name="合成美股",
            shareClass="ORDINARY",
            quantity="0.5",
            price="200",
            costMinor="9000",
            valuedAt=prior,
        )
    )
    if kind == "markets":
        meta["accounts"].append(dict(id="second", name="合成第二账户", navFen="90000"))
        meta["calendar"].extend(
            [
                dict(exchange="SSE", date="2026-01-13", close="2026-01-13T07:00:00Z", source="synthetic"),
                dict(exchange="NYSE", date="2026-01-12", close=prior, source="synthetic"),
                dict(exchange="NYSE", date="2026-01-13", close="2026-01-13T21:00:00Z", source="synthetic"),
            ]
        )
        writer.writerow(
            dict(
                account="second",
                evidence="synthetic",
                kind="cash",
                currency="CNY",
                cashMinor="10000",
                debtMinor="0",
                financing="separate",
            )
        )
        writer.writerow(
            dict(
                account="second",
                evidence="synthetic",
                kind="position",
                exchange="SSE",
                symbol="510300",
                issuerId="fund-A",
                name="合成沪市 ETF",
                shareClass="ETF",
                currency="CNY",
                quantity="100",
                price="1",
                costMinor="9800",
                valuedAt="2026-01-13T07:00:00Z",
            )
        )
        writer.writerow(
            dict(
                account="second",
                evidence="synthetic",
                kind="position",
                exchange="NYSE",
                symbol="BRK.B",
                issuerId="corp-US",
                name="合成普通股",
                shareClass="ORDINARY",
                currency="USD",
                quantity="0.25",
                price="400",
                costMinor="9400",
                valuedAt=prior,
            )
        )
    return meta, stream.getvalue().encode()


def demo(directory):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    directory.mkdir(mode=0o700, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    output(directory / "public.txt", base64.b64encode(key.public_key().public_bytes_raw()))
    # Independent illustrative histories with the same alias must not share a ledger.
    with tempfile.TemporaryDirectory() as tmp:
        for name in ("golden", "m2", "m2-update", "markets"):
            path = Path(tmp) / ("m2" if name == "m2-update" else name)
            doc, data = sample(name)
            metadata = encode(doc).encode()
            with closing(db.connect(path)) as c:
                db.initialize(c)
            with closing(connect_readonly(path)) as c:
                c.execute("BEGIN")
                _, receipt, _ = import_statement(c, metadata, data)
            with closing(db.connect(path)) as c:
                import_statement(c, metadata, data, confirm=receipt)
            with closing(connect_readonly(path)) as c:
                c.execute("BEGIN")
                body = fetch(c, doc["producer"], doc["scope"], int(doc["revision"]))
            output(directory / f"{name}.json", encode(envelope(body, key)).encode())
            output(directory / f"{name}.csv", data)
            output(directory / f"{name}-meta.json", metadata)


def bounded(path, limit):
    with path.open("rb") as stream:
        result = stream.read(limit + 1)
    if len(result) > limit:
        raise ValueError("input too large")
    return result


def execute(args):
    if args.command == "journey":
        from .broker_journey import generate

        generate(args.out, envelope, output)
        return
    if args.command == "demo":
        demo(args.out)
        return
    if args.command == "public":
        key = signing_key(args.signing_key)
        output(args.out, base64.b64encode(key.public_key().public_bytes_raw()))
        return
    if args.command == "drafts":
        drafts = request(args.origin, args.space, args.token_file)
        output(args.out, encode(drafts).encode())
        print("pending drafts", len(drafts["drafts"]))
        return
    if args.command == "publish":
        if args.signed:
            if (
                not args.public_key
                or args.signing_key
                or args.db
                or args.scope
                or args.producer
                or args.revision is not None
            ):
                raise ValueError("use --signed with --public-key alone")
            signed = checked_envelope(bounded(args.signed, 6 << 20), bounded(args.public_key, 128))
        else:
            if args.public_key or not all(
                (args.db, args.signing_key, args.scope, args.producer, args.revision)
            ):
                raise ValueError("explicit signing key, database and scope required")
            with closing(connect_readonly(args.db)) as conn:
                conn.execute("BEGIN")
                result = fetch(conn, args.producer, args.scope, args.revision)
            signed = envelope(result, signing_key(args.signing_key))
        print("WealthOS version", request(args.origin, args.space, args.token_file, signed))
        return
    if args.command == "init":
        # Explicit migration. Existing databases use the usual integrity and pre-upgrade backup guard.
        with closing(db.connect(args.db)) as conn:
            db.initialize(conn)
            if db.validate_schema(conn):
                raise ValueError("schema check failed")
        return
    if not args.db.is_file():
        raise ValueError("database required")
    write = args.command == "confirm"
    with closing((db.connect if write else connect_readonly)(args.db)) as conn:
        if not write:
            conn.execute("BEGIN")
        if args.command in {"preview", "confirm"}:
            result, receipt, state = import_statement(
                conn,
                bounded(args.meta, 2 << 20),
                bounded(args.csv, 4 << 20),
                research=args.research_db,
                confirm=args.confirm if write else None,
            )
            if not write:
                output(args.out, encode({"receipt": receipt, "snapshot": result}).encode())
            print(state, result["status"], receipt)
            return
        result = fetch(conn, args.producer, args.scope, args.revision)
        if args.command == "export":
            result = envelope(result, signing_key(args.signing_key))
        output(args.out, encode(result).encode())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="command", required=True)
    actions.add_parser("demo").add_argument("--out", type=Path, required=True)
    actions.add_parser("journey").add_argument("--out", type=Path, required=True)
    for name in ("init", "public", "preview", "confirm", "read", "export"):
        action = actions.add_parser(name)
        if name != "public":
            action.add_argument("--db", type=Path, required=True)
        if name in {"public", "preview", "read", "export"}:
            action.add_argument("--out", type=Path, required=True)
        if name in {"public", "export"}:
            action.add_argument("--signing-key", type=Path, required=True)
        if name in {"preview", "confirm"}:
            action.add_argument("--meta", type=Path, required=True)
            action.add_argument("--csv", type=Path, required=True)
            action.add_argument("--research-db", type=Path)
        if name == "confirm":
            action.add_argument("--confirm", required=True)
        if name in {"read", "export"}:
            action.add_argument("--producer", required=True)
            action.add_argument("--scope", required=True)
            action.add_argument("--revision", type=int, required=True)
    for name in ("publish", "drafts"):
        action = actions.add_parser(name)
        action.add_argument("--origin", required=True)
        action.add_argument("--space", required=True)
        action.add_argument("--token-file", type=Path, required=True)
        if name == "drafts":
            action.add_argument("--out", type=Path, required=True)
        else:
            action.add_argument("--db", type=Path)
            action.add_argument("--producer")
            action.add_argument("--scope")
            action.add_argument("--revision", type=int)
            action.add_argument("--signing-key", type=Path)
            action.add_argument("--signed", type=Path)
            action.add_argument("--public-key", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        execute(args)
    except Rejected as exc:
        parser.exit(2, f"WealthOS HTTP {exc.status}. No redirect or retry performed.\n")
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        HTTPException,
        OverflowError,
        csv.Error,
        OSError,
        sqlite3.Error,
    ) as exc:
        # Inputs can contain identifying text. Never echo paths, rows or private key errors.
        parser.exit(
            2, f"broker command rejected ({type(exc).__name__}); check input, schema and confirmation.\n"
        )


if __name__ == "__main__":
    main()
