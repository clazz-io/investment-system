"""CLI adapter for research using an explicitly selected local database."""

from contextlib import closing
from pathlib import Path
import json
import os
import tempfile

from .app.commands.research import import_release, record_failure
from .app.ports import SystemClock
from .app.queries.research import catalog, source_health
from .app.uow import connect_readonly
from .db import connect
from .ids import sha256_bytes
from .research_sources import MAX_BYTES, SOURCES, fetch, validate_url


def register(sub):
    commands = sub.add_parser("research").add_subparsers(dest="research_command", required=True)
    sources = commands.add_parser("sources")
    imp = commands.add_parser("ingest")
    imp.add_argument("--db", required=True)
    imp.add_argument("--series", choices=SOURCES, required=True)
    imp.add_argument("--url", required=True)
    imp.add_argument("--file", type=Path, help="import a locally saved official HTML file")
    imp.add_argument(
        "--reviewed",
        action="store_true",
        help="local file independently checked against the official release",
    )
    imp.add_argument("--table-image", type=Path, help="original image linked by an NEA release")
    imp.add_argument("--grid-ytd-cny-100m", help="reviewed cumulative investment in 100 million CNY")
    imp.add_argument("--revision", type=int, default=0)
    imp.add_argument("--dry-run", action="store_true")
    imp.add_argument("--archive", type=Path, help="retain original bytes by SHA-256 outside Git")
    health = commands.add_parser("health")
    health.add_argument("--db", required=True)
    health.add_argument("--as-of", required=True)
    report = commands.add_parser("report")
    report.add_argument("industry", choices=("aluminum", "grid"))
    report.add_argument("--db", required=True)
    report.add_argument("--as-of", required=True)
    report.add_argument("--format", choices=("json", "markdown"), default="json")
    report.add_argument("--scenario", type=Path, help="separate explicit aluminum assumptions JSON")
    filing = commands.add_parser("filing", help="record one checked public disclosure extraction")
    filing.add_argument("--db", required=True)
    filing.add_argument("--card", type=Path, required=True)
    filing.add_argument("--original", type=Path, required=True)
    filing.add_argument("--revision", type=int, default=0)
    filing.add_argument("--reviewed", action="store_true")
    for parser in (sources, imp, health, report, filing):
        parser.add_argument("--json", action="store_true", help="JSON output (default)")


def archive_original(directory, data, suffix):
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / (sha256_bytes(data) + suffix)
    with tempfile.NamedTemporaryFile(dir=directory) as temp:
        temp.write(data)
        temp.flush()
        try:
            os.link(temp.name, target)
        except FileExistsError:
            if target.read_bytes() != data:
                raise ValueError("archived content differs from its digest")


def ingest(conn, args, clock):
    sid, url = args.series, args.url
    validate_url(SOURCES[sid], url)
    data = None
    try:
        if args.file:
            with args.file.open("rb") as stream:
                data = stream.read(MAX_BYTES + 1)
        else:
            data = fetch(SOURCES[sid], url)
        if len(data) > MAX_BYTES:
            raise ValueError("release exceeds size limit")
        if args.archive and not args.dry_run:
            archive_original(args.archive, data, ".html")
        reviewed_table = None
        if args.table_image or args.grid_ytd_cny_100m is not None:
            if not (args.reviewed and args.table_image and args.grid_ytd_cny_100m):
                raise ValueError("supply the original image, its reviewed amount and --reviewed")
            with args.table_image.open("rb") as stream:
                image = stream.read(MAX_BYTES + 1)
            reviewed_table = (args.table_image.name, image, args.grid_ytd_cny_100m)
            if args.archive and not args.dry_run and len(image) <= MAX_BYTES:
                archive_original(args.archive, image, ".image")
        return import_release(
            conn,
            clock,
            sid,
            url,
            data,
            revision=args.revision,
            verified=not args.file or args.reviewed,
            dry_run=args.dry_run,
            network=not args.file,
            reviewed_table=reviewed_table,
        )
    except (ValueError, OSError) as exc:
        if not args.dry_run:
            record_failure(conn, clock, sid, url, exc, sha256_bytes(data) if data else None)
        raise


def execute(args):
    if args.research_command == "sources":
        return catalog()
    if not Path(args.db).is_file():
        raise ValueError("initialize an explicit research database with ledger init --db first")
    writable = args.research_command == "filing" or (args.research_command == "ingest" and not args.dry_run)
    with closing((connect if writable else connect_readonly)(args.db)) as conn:
        if args.research_command == "ingest":
            return ingest(conn, args, SystemClock())
        if args.research_command == "filing":
            from .app.commands.grid import register_filing

            card = json.loads(args.card.read_text(encoding="utf-8"))
            return register_filing(
                conn, SystemClock(), card, args.original.read_bytes(), args.revision, args.reviewed
            )
        if args.research_command == "report":
            from .app.queries.industries import aluminum_report, grid_report

            scenario = json.loads(args.scenario.read_text()) if args.scenario else None
            if args.industry == "grid" and scenario is not None:
                raise ValueError("margin scenarios apply to aluminum only")
            result = (
                grid_report(conn, args.as_of)
                if args.industry == "grid"
                else aluminum_report(conn, args.as_of, scenario)
            )
            if args.format == "markdown":
                from .research_reports import markdown

                return markdown(result, "电解铝研究" if args.industry == "aluminum" else "电网设备研究")
            return result
        return [source_health(conn, sid, args.as_of) for sid in SOURCES]
