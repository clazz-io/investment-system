"""CLI adapter for research using an explicitly selected local database."""

from contextlib import closing
from dataclasses import asdict
from pathlib import Path
import json

from .app.commands.research import import_release, record_failure
from .app.ports import SystemClock
from .research_strategy import INDUSTRIES, strategy
from .app.queries.industries import REPORTS
from .app.queries.research import catalog, source_health
from .app.uow import connect_readonly
from .db import connect
from .boundaries import bounded
from .ids import sha256_bytes
from .research_store import archive_original
from .research_sources import MAX_BYTES, SOURCES, fetch, validate_url


def register(sub):
    commands = sub.add_parser("research").add_subparsers(dest="research_command", required=True)
    inbox = commands.add_parser("collect", help="collect a local JSON announcement for human review")
    inbox.add_argument("--input", type=Path, required=True)
    sync = commands.add_parser("collect-series", help="collect verified observations from the existing refresh ledger")
    sync.add_argument("--series", required=True)
    sync.add_argument("--theme", required=True)
    reviews = commands.add_parser("review-items")
    reviews.add_argument("--as-of")
    evidence_copy = commands.add_parser("review-original")
    evidence_copy.add_argument("--id", required=True)
    evidence_copy.add_argument("--as-of")
    decide = commands.add_parser("review-item")
    decide.add_argument("--id", required=True)
    decide.add_argument("--outcome", choices=("acknowledged", "dismissed"), required=True)
    decide.add_argument("--note", required=True)
    for parser in (inbox, sync, reviews, evidence_copy, decide):
        parser.add_argument("--db", required=True)
    holdings = commands.add_parser("holding-review", help="compare observed exposures with candidate research cards")
    holdings.add_argument("--account", required=True)
    holdings.add_argument("--db", required=True)
    holdings.add_argument(
        "--research-db",
        type=Path,
        help="optional separate research database, writable only for confirmed review",
    )
    holdings.add_argument("--input", type=Path)
    from . import cockpit_cli

    cockpit_cli.register(commands, holdings)
    comparison = commands.add_parser("opportunities", help="compare three-year enterprise DCF scenarios")
    comparison.add_argument("--input", type=Path, required=True)
    imp_pool = commands.add_parser("pool-import", help="preview a local research pool JSON snapshot")
    imp_pool.add_argument("--db", required=True)
    imp_pool.add_argument("--input", type=Path, required=True)
    imp_pool.add_argument("--confirm", metavar="PREVIEW_SHA256")
    queue = commands.add_parser("pool-queue", help="show latest visible company research cards")
    queue.add_argument("--db", required=True)
    queue.add_argument("--as-of", help="timezone-aware timestamp")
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
    from . import cockpit_cli

    if args.research_command in (*cockpit_cli.READS, *cockpit_cli.COMMANDS, "pool-convert") or (
        args.research_command == "holding-review" and args.input is None
    ):
        return cockpit_cli.execute(args)
    if args.research_command == "holding-review" and (
        args.confirm or args.key or args.as_of or args.historical or args.primary
    ):
        raise ValueError("legacy experiment cannot be confirmed")
    if args.research_command == "opportunities":
        from .opportunities import compare
        from .research_pools import read_json

        return compare(read_json(bounded(args.input)))
    if args.research_command == "strategy":
        return strategy(args.industry, args.segment, args.symbol, as_of=args.as_of)
    if args.research_command == "sources":
        return catalog()
    if not Path(args.db).is_file():
        raise ValueError("initialize an explicit research database with ledger init --db first")
    if args.research_command in ("collect", "collect-series", "review-items", "review-original", "review-item"):
        from .research_cycle import collect, decide, original, refresh_events, reviews
        clock = SystemClock()
        reader = args.research_command in ("review-items", "review-original")
        with closing((connect_readonly if reader else connect)(args.db)) as conn:
            if args.research_command == "review-original":
                return original(conn, args.id, args.as_of or clock.now().isoformat())
            if reader:
                return reviews(conn, args.as_of or clock.now().isoformat())
            if args.research_command == "collect":
                return collect(conn, bounded(args.input).decode("utf-8"), clock)
            if args.research_command == "collect-series":
                return refresh_events(conn, args.series, args.theme, clock)
            if len(args.note.encode()) > 16384:
                raise ValueError("review note too long")
            return decide(conn, args.id, args.outcome, args.note, clock)
    if args.research_command == "holding-review":
        from .holding_research import holding_research
        from .research_pools import read_json

        doc = read_json(bounded(args.input))
        with closing(connect_readonly(args.db)) as conn:
            conn.execute("BEGIN")
            if args.research_db is None or args.research_db.resolve() == Path(args.db).resolve():
                return holding_research(conn, args.account, doc)
            with closing(connect_readonly(args.research_db)) as research:
                research.execute("BEGIN")
                return holding_research(conn, args.account, doc, research_conn=research)
    if args.research_command == "pool-import":
        from .research_pools import import_status, preview, save, review_mapping

        doc, receipt = preview(bounded(args.input, 5 << 20))
        if args.confirm is None:
            with closing(connect_readonly(args.db)) as conn:
                conn.execute("BEGIN")
                status = import_status(conn, doc, receipt)
                bound, mappings = review_mapping(conn, doc, receipt, SystemClock().now())
            return {
                "status": "preview",
                "change": status,
                "receipt": receipt if status == "already_imported" else bound,
                "content_receipt": receipt,
                "snapshot": doc,
                "mappings": mappings,
            }
        with closing(connect(args.db)) as conn:
            status = save(conn, doc, receipt, SystemClock().now(), confirmation=args.confirm)
        return {"status": status, "receipt": receipt}
    if args.research_command == "pool-queue":
        from datetime import datetime
        from .research_pools import queue
        cutoff = datetime.fromisoformat(args.as_of) if args.as_of else SystemClock().now()
        if cutoff.tzinfo is None:
            raise ValueError("as-of requires timezone")
        with closing(connect_readonly(args.db)) as conn:
            return queue(conn, cutoff)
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

            from .research_pools import read_json

            card = read_json(bounded(args.card))
            return register_filing(
                conn, SystemClock(), card, bounded(args.original, 32 << 20), args.revision, args.reviewed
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
