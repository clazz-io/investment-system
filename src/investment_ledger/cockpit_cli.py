"""CLI adapter for the R1 recorded-state workflow."""

import os
from contextlib import ExitStack, closing
from pathlib import Path

from .app.commands.cockpit import command, snapshot
from .app.ports import SystemClock
from .app.queries import cockpit as query
from .app.uow import connect_readonly
from .boundaries import LOCAL, bounded
from .db import connect
from .financial_facts import financial_snapshot
from .research_pools import preview, read_json
from .research_store import Book, cutoff, encode, original

COMMANDS = (
    "identity-review",
    "evidence-import",
    "verify",
    "thesis-import",
    "facts-import",
    "market-import",
    "valuation-run",
    "valuation-review",
    "review-open",
    "feedback",
)
READS = (
    "company-profile",
    "opportunity-list",
    "valuation-list",
    "thesis",
    "financial-snapshot",
    "context-export",
    "mobile-export",
    "cockpit",
    "research-check",
    "evidence-list",
    "filing-list",
    "filing-check",
    "migration-check",
    "evidence-original",
)


def register(commands, holdings):
    holdings.add_argument("--as-of")
    holdings.add_argument("--primary", type=Path)
    holdings.add_argument("--historical", action="store_true")
    for n in (*COMMANDS, "holding-review", *READS, "pool-convert"):
        p = holdings if n == "holding-review" else commands.add_parser(n)
        if n not in ("holding-review", "pool-convert"):
            p.add_argument("--db", required=True, type=Path)
        if n in COMMANDS or n == "pool-convert":
            p.add_argument("--input", type=Path, required=True)
        if n == "evidence-import":
            p.add_argument("--original", type=Path, required=True)
        if n in COMMANDS or n == "holding-review":
            p.add_argument("--key")
            p.add_argument("--confirm")
        if n in READS:
            p.add_argument("--as-of")
        if n == "company-profile":
            p.add_argument("--security", required=True)
        if n == "mobile-export":
            p.add_argument("--schema-version", choices=(1, 2), type=int, default=2)
            p.add_argument("--track-security", action="append", default=[], metavar="SECURITY_ID",
                           help="also export this verified research listing, repeatable")
            p.add_argument(
                "--include-balances", action="store_true", help="include private account NAV, share counts and weights"
            )
        if n in ("cockpit", "mobile-export"):
            p.add_argument("--account", required=n == "mobile-export")
            p.add_argument("--research-db", type=Path)
        if n in ("thesis", "evidence-original", "filing-check"):
            p.add_argument("--id", required=True)
        if n == "financial-snapshot":
            p.add_argument("--company", required=True)
            p.add_argument("--period-end", required=True)
            p.add_argument("--period-type", choices=("annual", "ttm"), default="annual")
        if n == "context-export":
            p.add_argument("--review", required=True)
        if n == "pool-convert":
            p.add_argument("--pool", required=True)
            p.add_argument("--version", required=True, type=int)
        if n in ("mobile-export", "context-export", "pool-convert", "evidence-original"):
            p.add_argument("--output", type=Path, required=True)
        if n == "opportunity-list":
            p.add_argument("--page", type=int, default=1)
            p.add_argument("--query", default="")
            p.add_argument("--order", default="pool")
            p.add_argument("--unique", action="store_true")


def write(path, data):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(data)


def convert(a):
    from .research_store import digest
    from .universe import _exchange, _watchlist_members

    raw = bounded(a.input, 5 << 20)
    members = []
    for rank, (symbol, (name, _)) in enumerate(_watchlist_members(raw.decode("utf-8-sig")).items(), 1):
        members.append(
            dict(
                exchange=_exchange(symbol),
                code=symbol.split(".")[0],
                name=name,
                rank=rank,
                group="watch",
                stage="draft",
            )
        )
    doc, receipt = preview(
        encode(dict(pool=a.pool, version=a.version, source="markdown:" + digest(raw), members=members))
    )
    write(a.output, encode(doc).encode())
    return dict(receipt=receipt, members=len(members), status="preview")


def execute(a):
    n = a.research_command
    if n == "pool-convert":
        return convert(a)
    LOCAL.authorize("read")
    path = Path(getattr(a, "research_db", None) or a.db)
    if not path.is_file():
        raise ValueError("initialize the database first")
    writing = n in COMMANDS or n == "holding-review"
    with ExitStack() as stack:
        conn = stack.enter_context(closing((connect if writing and a.confirm else connect_readonly)(path)))
        ledger = (
            conn
            if Path(a.db).resolve() == path.resolve()
            else stack.enter_context(closing(connect_readonly(a.db)))
        )
        if writing:
            if n == "holding-review":
                payload = dict(
                    account=a.account,
                    as_of=a.as_of,
                    historical=a.historical,
                    primary=read_json(bounded(a.primary)) if a.primary else {},
                )
            else:
                payload = read_json(bounded(a.input))
            return command(
                conn,
                n,
                payload,
                confirm=a.confirm,
                key=a.key,
                ledger=ledger,
                raw=bounded(a.original, 32 << 20) if n == "evidence-import" else None,
            )
        stack.enter_context(snapshot(conn))
        stack.enter_context(snapshot(ledger))
        if n in ("migration-check", "research-check"):
            from .research_recovery import inspect_store, validate

            return inspect_store(conn) if n == "migration-check" else validate(conn)
        now = SystemClock().now()
        b = Book(conn, cutoff(a.as_of, now))
        if n == "mobile-export":
            from .app.queries.mobile import mobile_snapshot

            mobile_data = mobile_snapshot(
                b, ledger, a.account, a.include_balances, a.track_security,
                version=a.schema_version, generated_at=now.isoformat(),
            )
            data = encode(mobile_data).encode()
            if len(data) > 8 << 20:
                raise ValueError("mobile snapshot exceeds 8 MiB")
            write(a.output, data)
            return dict(status="exported", bytes=len(data), as_of=b.at, includes_balances=a.include_balances)
        if n == "company-profile":
            return query.company(b, a.security)
        if n == "opportunity-list":
            return query.opportunities(b, a.query, a.unique, a.order, a.page)
        if n == "valuation-list":
            return query.valuation_rows(b)
        if n == "thesis":
            return b.get("thesis", a.id)
        if n == "filing-list":
            return query.filings(b)
        if n == "filing-check":
            return query.filing_check(b, a.id)
        if n == "evidence-list":
            return [dict(r, status=b.decision(r["ref"])[0]) for r in b.rows("evidence")]
        if n == "evidence-original":
            d = b.get("evidence", a.id)["data"]
            write(a.output, original(conn, d["original_sha256"]).read_bytes())
            return dict(sha256=d["original_sha256"])
        if n == "financial-snapshot":
            return financial_snapshot(b, a.company, a.period_end, a.period_type)
        if n == "context-export":
            body = query.context(b, a.review)
            write(a.output, encode(dict(body, generated_at=now.isoformat())).encode())
            return dict(context_hash=body["context_hash"])
        return query.cockpit(b, ledger, a.account)
