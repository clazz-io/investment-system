"""CLI adapter for research using an explicitly selected local database."""

from contextlib import closing
from dataclasses import asdict
from pathlib import Path
import json
import os
import tempfile

from .app.commands.research import import_release, record_failure
from .app.ports import SystemClock
from .research_strategy import INDUSTRIES, strategy
from .app.queries.industries import REPORTS
from .app.queries.research import catalog, source_health
from .app.uow import connect_readonly
from .db import connect
from .ids import sha256_bytes
from .research_sources import MAX_BYTES, SOURCES, fetch, validate_url


def register(sub):
    commands = sub.add_parser("research").add_subparsers(dest="research_command", required=True)
    plan = commands.add_parser("strategy", help="inspect sector, segment and company research rules")
    plan.add_argument("industry", choices=INDUSTRIES)
    plan.add_argument("--segment")
    plan.add_argument("--symbol")
    plan.add_argument("--as-of", help="select rules effective by this timestamp")
    company = commands.add_parser("company", help="reconcile product accounts and compare annual drivers")
    company.add_argument("--symbol", required=True)
    company.add_argument("--db", required=True)
    company.add_argument("--as-of", required=True)
    company.add_argument("--period", help="December year-end, default latest visible filing")
    company.add_argument("--format", choices=("json", "markdown"), default="json")
    valuation = commands.add_parser("valuation", help="project dairy financial statements and discount FCFF")
    valuation.add_argument("--symbol", required=True)
    valuation.add_argument("--db", required=True)
    valuation.add_argument("--as-of", required=True)
    valuation.add_argument("--assumptions", type=Path, required=True)
    sector = commands.add_parser("sector-valuation", help="conditional enterprise value with explicit sector drivers")
    sector.add_argument("industry", choices=INDUSTRIES)
    sector.add_argument("--symbol", required=True)
    sector.add_argument("--db", required=True)
    sector.add_argument("--as-of", required=True)
    inputs = sector.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--assumptions", type=Path)
    inputs.add_argument("--template", action="store_true", help="show empty assumptions bound to both receipts")
    sector.add_argument("--json", action="store_true", help="JSON output (default)")
    freeze = commands.add_parser(
        "policy-freeze", help="freeze a reviewed issuer judgment at a trade announcement"
    )
    review = commands.add_parser("policy-review", help="compare later disclosures to a frozen judgment")
    stress = commands.add_parser("policy-stress", help="price a finite conditional trade shock")
    for parser in (freeze, review, stress):
        parser.add_argument("--db", required=True)
        parser.add_argument("--input", type=Path, required=True)
    for parser in (freeze, review):
        parser.add_argument("--originals", type=Path, required=True)
    for parser in (review, stress):
        parser.add_argument("--freeze-id", required=True)
    review.add_argument("--as-of", required=True)
    sources = commands.add_parser("sources")
    from .research_refresh import SERIES
    refresh = commands.add_parser("refresh", help="check official series and retain the original releases")
    refresh.add_argument("--db", required=True)
    refresh.add_argument("--archive", type=Path)
    refresh.add_argument("--dry-run", action="store_true")
    refresh.add_argument("--series", action="append", choices=SERIES)
    refresh.add_argument("--bulletin", help="official JYG price bulletin URL")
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
    evidence = commands.add_parser("evidence", help="find recorded company research evidence at a cutoff")
    evidence.add_argument("--industry", choices=INDUSTRIES)
    evidence_freeze = commands.add_parser("evidence-freeze", help="record a scoped annual company evidence card")
    for parser in (evidence, evidence_freeze):
        parser.add_argument("--db", required=True)
        parser.add_argument("--as-of", required=True)
        parser.add_argument("--segment", required=parser is evidence_freeze)
        parser.add_argument("--symbol", required=parser is evidence_freeze)
        parser.add_argument("--period", required=parser is evidence_freeze, help="December year-end (YYYY-MM-DD)")
    health = commands.add_parser("health")
    health.add_argument("--db", required=True)
    health.add_argument("--as-of", required=True)
    overview = commands.add_parser("overview", help="compare industry evidence and pending reviews")
    overview.add_argument("--db", required=True)
    overview.add_argument("--as-of", required=True)
    overview.add_argument("--format", choices=("json", "markdown"), default="json")
    overview.add_argument("--json", action="store_true", help="JSON output (default)")
    report = commands.add_parser("report")
    report.add_argument("industry", choices=INDUSTRIES)
    report.add_argument("--segment", help="consumer or electronics segment for a scoped report")
    report.add_argument("--symbol", help="covered company within the selected segment")
    report.add_argument("--period", help="December year-end of the selected company report")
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
    for parser in (plan, sources, imp, health, report, filing, company, valuation, freeze, review, stress, evidence, evidence_freeze):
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
    if args.research_command == "strategy":
        return strategy(args.industry, args.segment, args.symbol, as_of=args.as_of)
    if args.research_command == "sources":
        return catalog()
    if not Path(args.db).is_file():
        raise ValueError("initialize an explicit research database with ledger init --db first")
    writable = args.research_command in ("filing", "policy-freeze", "evidence-freeze") or (
        args.research_command in ("ingest", "refresh") and not args.dry_run
    )
    with closing((connect if writable else connect_readonly)(args.db)) as conn:
        if args.research_command == "refresh":
            from .research_refresh import SERIES, refresh

            if not args.dry_run and args.archive is None:
                raise ValueError("supply --archive to retain originals")
            return refresh(conn, SystemClock(), args.archive, series=args.series or SERIES,
                           bulletin=args.bulletin, dry_run=args.dry_run)
        if args.research_command == "overview":
            from .app.queries.research_board import research_board
            from .research_reports import overview_markdown

            board = research_board(conn, args.as_of)
            return overview_markdown(board) if args.format == "markdown" else board
        if args.research_command == "evidence":
            from .app.queries.industries import company_evidence_cards

            return company_evidence_cards(conn, args.as_of, industry=args.industry, segment=args.segment,
                                          symbol=args.symbol, period=args.period)
        if args.research_command == "evidence-freeze":
            from .app.commands.evidence import register_company_evidence

            receipt = register_company_evidence(conn, SystemClock(), segment=args.segment, symbol=args.symbol,
                                                period=args.period, as_of=args.as_of)
            return asdict(receipt)
        if args.research_command in ("policy-freeze", "policy-review", "policy-stress"):
            from .policy_impact import conditional_value, freeze_judgment, load_frozen, review_judgment

            payload = json.loads(args.input.read_text(encoding="utf-8"))
            if args.research_command == "policy-freeze":
                return freeze_judgment(conn, payload, args.originals, SystemClock())
            frozen, receipt = load_frozen(conn, args.freeze_id)
            if args.research_command == "policy-review":
                report = review_judgment(frozen, payload, args.originals, args.as_of)
            else:
                report = conditional_value(frozen, payload)
            return json.loads(json.dumps(dict(freeze_receipt=receipt, **report), default=str))
        if args.research_command == "sector-valuation":
            from .app.queries.watchlists import visible_topics
            from .issuer_review import scenario_value
            from .macro_data import _as_of

            topics = visible_topics(Path(args.db), _as_of(args.as_of)) if args.industry == "electronics" else {}
            payload = None if args.template else json.loads(args.assumptions.read_text(encoding="utf-8"))
            return scenario_value(conn, args.symbol, args.industry, args.as_of, payload,
                                  topics=topics, template=args.template)
        if args.research_command == "valuation":
            from .valuation import valuation_report

            return valuation_report(conn, args.symbol, args.as_of, json.loads(args.assumptions.read_text()))
        if args.research_command == "company":
            from .company_products import company_report
            from .issuer_review import baseline
            from .research_reports import company_markdown

            result = company_report(conn, args.symbol, args.as_of, args.period)
            result["baseline"] = baseline(conn, args.symbol, args.as_of, args.period)
            return company_markdown(result) if args.format == "markdown" else result
        if args.research_command == "ingest":
            return ingest(conn, args, SystemClock())
        if args.research_command == "filing":
            from .app.commands.grid import register_filing

            card = json.loads(args.card.read_text(encoding="utf-8"))
            return register_filing(
                conn, SystemClock(), card, args.original.read_bytes(), args.revision, args.reviewed
            )
        if args.research_command == "report":
            spec = INDUSTRIES[args.industry]
            if args.scenario and not spec.get("scenario"):
                raise ValueError("margin scenarios apply to aluminum only")
            options = {"scenario": json.loads(args.scenario.read_text())} if args.scenario else {}
            if args.segment or args.symbol or args.period:
                if args.industry == "electronics" and not (args.symbol or args.period):
                    options["segment"] = args.segment
                elif args.industry == "consumer":
                    options.update(segment=args.segment, symbol=args.symbol, period=args.period)
                else:
                    raise ValueError("company-scoped reports currently support the consumer case")
            result = REPORTS[args.industry](conn, args.as_of, **options)
            if args.format == "markdown":
                from .research_reports import markdown

                return markdown(result, spec["name"] + "研究")
            return result
        return [source_health(conn, sid, args.as_of) for sid in SOURCES]
