"""FastAPI application factory. Imported lazily by ``ledger web`` so the core
package stays usable without the ``[web]`` extra."""
from __future__ import annotations

from contextlib import closing
import sqlite3
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from itsdangerous import TimestampSigner

from ..app import audit as audit_module
from ..app.calendar import DEFAULT_EXCHANGE, calendar_status, now_shanghai
from ..app.dto import to_json
from ..app.errors import AppError
from ..app.ports import SystemClock
from ..app.queries import dashboard as dashboard_queries
from ..app.queries import health as health_queries
from ..app.queries import portfolios as portfolio_queries
from ..app.queries import audit as audit_queries
from ..app.queries import macro as macro_queries
from ..app.queries.watchlists import visible_topics
from ..app.queries.validation import validation_result
from ..cockpit_history import end_of_day
from ..db import SCHEMA_VERSION
from ..macro_data import _as_of
from .deps import DatabasePool, WebConfig, require_session
from .security import (
    CSRF_COOKIE,
    SECURITY_HEADERS,
    SESSION_COOKIE,
    SESSION_MAX_AGE_SECONDS,
    SessionManager,
    TokenFile,
    hash_token,
    host_allowed,
    load_signing_key,
)

_WEB_DIR = Path(__file__).resolve().parent
_templates = Jinja2Templates(directory=str(_WEB_DIR / "templates"))


def _shanghai_today(clock: SystemClock) -> date:
    return now_shanghai(clock.now()).date()


def _resolve_account(pool: DatabasePool, account_ref: str) -> str:
    from ..db import account_reference

    conn = pool.connect()
    try:
        row = conn.execute(
            "SELECT account_id FROM accounts WHERE account_ref = ?", (account_ref,)
        ).fetchone()
        if row is None:
            # legacy rows created before the v3 backfill: derive the reference
            for candidate in conn.execute(
                "SELECT account_id, account_ref FROM accounts"
            ):
                if (candidate["account_ref"] or account_reference(candidate["account_id"])) == account_ref:
                    return candidate["account_id"]
    finally:
        conn.close()
    if row is None:
        raise AppError("not_found", f"unknown account reference: {account_ref}", http_status=404)
    return row["account_id"]


def create_app(
    *,
    db_path: Path,
    host: str = "127.0.0.1",
    port: int = 8787,
    read_only: bool = False,
    allow_remote: bool = False,
    demo: bool = False,
    token_path: Path | None = None,
    secret_path: Path | None = None,
    secret_env: str | None = None,
    bootstrap_token: str | None = None,
) -> FastAPI:
    allowed_hosts = {f"{host}:{port}", host}
    if host == "127.0.0.1":
        allowed_hosts.add("localhost")
        allowed_hosts.add(f"localhost:{port}")
    config = WebConfig(
        db_path=db_path,
        allowed_hosts=frozenset(allowed_hosts),
        read_only=read_only,
        demo=demo,
    )
    pool = DatabasePool(db_path)
    sessions = SessionManager(
        load_signing_key(secret_path or (db_path.parent / "web-secret"), env_value=secret_env)
    )
    if bootstrap_token is None:
        bootstrap_token = TokenFile(
            token_path or (db_path.parent / "web-token")
        ).ensure()
    token_hash = hash_token(bootstrap_token)
    clock = SystemClock()

    app = FastAPI(title="Investment Ledger", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.config = config
    app.state.token_hash = token_hash

    _login_attempts: dict[str, int] = {}

    @app.middleware("http")
    async def security_baseline(request: Request, call_next):
        host_header = request.headers.get("host", "")
        if not host_allowed(host_header, config.allowed_hosts):
            return JSONResponse(
                {"code": "forbidden_origin", "detail": "host not allowed"},
                status_code=403,
            )
        origin = request.headers.get("origin")
        if origin and request.method != "GET":
            from urllib.parse import urlsplit

            origin_host = urlsplit(origin).netloc
            if origin_host and origin_host not in config.allowed_hosts:
                return JSONResponse(
                    {"code": "forbidden_origin", "detail": "origin not allowed"},
                    status_code=403,
                )
        response = await call_next(request)
        for key, value in SECURITY_HEADERS.items():
            response.headers.setdefault(key, value)
        response.headers["X-Request-Id"] = request.headers.get("x-request-id") or ""
        return response

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError):
        return JSONResponse(
            {
                "type": f"https://ledger.local/problems/{exc.code}",
                "title": exc.message,
                "status": exc.http_status,
                "code": exc.code,
                "detail": exc.message,
                "request_id": request.headers.get("x-request-id"),
            },
            status_code=exc.http_status,
            media_type="application/problem+json",
        )

    def actor_dep(request: Request) -> str:
        return require_session(request, sessions)

    RequireSession = Depends(actor_dep)

    @app.get("/healthz")
    def healthz() -> dict[str, object]:
        db_ok = True
        try:
            conn = pool.connect()
            try:
                conn.execute("SELECT 1")
            finally:
                conn.close()
        except (OSError, sqlite3.Error):
            db_ok = False
        return {
            "status": "ok" if db_ok else "error",
            "schema_version": SCHEMA_VERSION,
            "db_ok": db_ok,
            "read_only": config.read_only,
            "demo": config.demo,
        }

    @app.post("/api/v1/session")
    async def create_session(request: Request):
        client = request.client.host if request.client else "unknown"
        _login_attempts[client] = _login_attempts.get(client, 0)
        if _login_attempts[client] >= 10:
            raise AppError("rate_limited", "too many login attempts", http_status=429)
        payload = await request.json()
        token = payload.get("token") if isinstance(payload, dict) else None
        if not isinstance(token, str) or hash_token(token) != token_hash:
            _login_attempts[client] += 1
            raise AppError("unauthenticated", "invalid token", http_status=401)
        _login_attempts[client] = 0
        cookie_value, csrf = sessions.issue("local")
        response = JSONResponse({"actor": "local", "csrf_token": csrf})
        response.set_cookie(
            SESSION_COOKIE, cookie_value, max_age=SESSION_MAX_AGE_SECONDS,
            httponly=True, samesite="strict", path="/",
        )
        response.set_cookie(
            CSRF_COOKIE, csrf, max_age=SESSION_MAX_AGE_SECONDS,
            httponly=False, samesite="strict", path="/",
        )
        return response

    def _dashboard_json(account_ref: str | None, as_of: date | None = None) -> dict[str, object]:
        conn = pool.connect()
        try:
            account_id = None if account_ref is None else _resolve_account(pool, account_ref)
            board = dashboard_queries.build(conn, as_of=as_of or _shanghai_today(clock), account_id=account_id)
            return to_json(board)
        finally:
            conn.close()

    @app.get("/api/v1/meta", dependencies=[RequireSession])
    def api_meta() -> dict[str, object]:
        conn = pool.connect()
        try:
            from ..db import account_reference

            accounts = [
                {
                    "ref": row["account_ref"] or account_reference(row["account_id"]),
                    "display_name": row["display_name"]
                    or row["account_ref"]
                    or account_reference(row["account_id"]),
                    "account_type": row["account_type"],
                    "broker_redacted": True,
                }
                for row in conn.execute(
                    "SELECT account_id, account_ref, display_name, account_type FROM accounts "
                    "ORDER BY created_at, account_id"
                )
            ]
            rule = conn.execute(
                "SELECT rule_id FROM active_rules WHERE scope = 'risk'"
            ).fetchone()
            if rule is None:
                rule = conn.execute(
                    "SELECT rule_id FROM rule_versions ORDER BY created_at DESC LIMIT 1"
                ).fetchone()
            cutoffs = {
                "prices": conn.execute(
                    "SELECT MAX(trade_date) AS day FROM market_prices"
                ).fetchone()["day"],
                "snapshots": conn.execute(
                    "SELECT MAX(as_of_date) AS day FROM account_snapshots"
                ).fetchone()["day"],
            }
            return {
                "schema_version": SCHEMA_VERSION,
                "accounts": accounts,
                "active_rule_id": None if rule is None else rule["rule_id"],
                "data_cutoff": cutoffs,
                "read_only": config.read_only,
                "demo": config.demo,
            }
        finally:
            conn.close()

    @app.get("/api/v1/dashboard", dependencies=[RequireSession])
    def api_dashboard(account: str | None = None, as_of: date | None = None) -> dict[str, object]:
        return _dashboard_json(account, as_of)

    @app.get("/api/v1/data-health", dependencies=[RequireSession])
    def api_data_health(account: str | None = None) -> dict[str, object]:
        conn = pool.connect()
        try:
            account_id = None if account is None else _resolve_account(pool, account)
            health = health_queries.DataHealthService().evaluate(
                conn, as_of=_shanghai_today(clock), account_id=account_id
            )
            payload = to_json(health.to_dict())
            payload["issues"] = to_json(health.issues)
            return payload
        finally:
            conn.close()

    @app.get("/api/v1/accounts/{account_ref}/positions", dependencies=[RequireSession])
    def api_positions(account_ref: str, as_of: str | None = None):
        account_id = _resolve_account(pool, account_ref)
        conn = pool.connect()
        try:
            day = date.fromisoformat(as_of) if as_of else _shanghai_today(clock)
            holdings = portfolio_queries.holdings_at(conn, account_id, day)
            snapshot_date, rows = portfolio_queries.positions(conn, account_id, day, holdings=holdings)
            return to_json({
                "account_ref": account_ref,
                "snapshot_date": snapshot_date,
                "as_of": day.isoformat(),
                "positions": rows,
                "holdings_status": holdings.status,
                "reason_codes": holdings.reasons,
            })
        finally:
            conn.close()

    @app.get("/api/v1/accounts/{account_ref}/risk", dependencies=[RequireSession])
    def api_risk(account_ref: str, as_of: str | None = None):
        account_id = _resolve_account(pool, account_ref)
        conn = pool.connect()
        try:
            day = date.fromisoformat(as_of) if as_of else _shanghai_today(clock)
            view = portfolio_queries.risk_view(conn, account_id, day)
            if view is None:
                raise AppError(
                    "not_found", "risk state unavailable for this account", http_status=404
                )
            return to_json({"account_ref": account_ref, "as_of": day.isoformat(), "risk": view})
        finally:
            conn.close()

    @app.get("/api/v1/validation", dependencies=[RequireSession])
    def api_validation() -> dict[str, object]:
        conn = pool.connect()
        try:
            return to_json(validation_result(conn))
        finally:
            conn.close()

    @app.get("/api/v1/audit", dependencies=[RequireSession])
    def api_audit(limit: int = 50) -> dict[str, object]:
        conn = pool.connect()
        try:
            return {"entries": to_json(audit_queries.tail(conn, limit))}
        finally:
            conn.close()

    @app.get("/api/v1/audit/verify", dependencies=[RequireSession])
    def api_audit_verify() -> dict[str, object]:
        conn = pool.connect()
        try:
            return audit_queries.verify(conn)
        finally:
            conn.close()

    @app.get("/api/v1/sectors", dependencies=[RequireSession])
    def api_sectors(as_of: date | None = None) -> dict[str, object]:
        from ..app.queries import sectors as sector_queries

        conn = pool.connect()
        try:
            day = as_of or _shanghai_today(clock)
            states = sector_queries.latest_states(conn, day)
            return to_json({
                "as_of": day.isoformat(),
                "states": states,
                "open_calls": sector_queries.open_calls(conn, as_of=day),
            })
        finally:
            conn.close()

    # ---- Server-rendered pages -------------------------------------------------

    def journal_cutoff(as_of: str | None):
        if as_of is None:
            return clock.now()
        if len(as_of) == 10:
            try:
                return end_of_day(date.fromisoformat(as_of))
            except ValueError as exc:
                raise AppError("invalid_date", "expected YYYY-MM-DD") from exc
        return _as_of(as_of)

    def journal_topics(cutoff):
        if config.demo or allow_remote:
            return {}
        return visible_topics(db_path, min(clock.now(), cutoff))

    def _render(request: Request, template: str, context: dict[str, object]):
        context.setdefault("demo", config.demo)
        context.setdefault("read_only", config.read_only)
        context.setdefault("local_research", not (config.demo or allow_remote))
        return _templates.TemplateResponse(request, template, context)

    @app.get("/login")
    def login_page(request: Request):
        return _render(request, "login.html", {})

    @app.get("/", dependencies=[RequireSession])
    def today_page(request: Request, as_of: date | None = None):
        payload = _dashboard_json(None, as_of)
        cutoff = end_of_day(as_of) if as_of else clock.now()
        with closing(pool.connect()) as conn:
            board = review_summary(conn, cutoff)
        return _render(request, "today.html", {
            "dashboard": payload, "topics": journal_topics(cutoff), "board": board,
            "day": now_shanghai(cutoff).date(), "labels": REVIEW_LABELS,
        })

    @app.get("/data", dependencies=[RequireSession])
    def data_page(request: Request):
        conn = pool.connect()
        try:
            health = health_queries.DataHealthService().evaluate(
                conn, as_of=_shanghai_today(clock)
            )
            return _render(request, "health.html", {"health": to_json(health.to_dict())})
        finally:
            conn.close()

    @app.get("/portfolio/{account_ref}", dependencies=[RequireSession])
    def portfolio_page(request: Request, account_ref: str, as_of: date | None = None):
        account_id = _resolve_account(pool, account_ref)
        conn = pool.connect()
        try:
            day = as_of or _shanghai_today(clock)
            holdings = portfolio_queries.holdings_at(conn, account_id, day)
            snapshot_date, position_rows = portfolio_queries.positions(conn, account_id, day, holdings=holdings)
            risk = portfolio_queries.risk_view(conn, account_id, day, holdings=holdings)
            return _render(request, "portfolio.html", {
                "account_ref": account_ref,
                "snapshot_date": snapshot_date,
                "positions": to_json(position_rows),
                "as_of": day.isoformat(),
                "holdings_status": holdings.status,
                "risk": None if risk is None else to_json(risk),
            })
        finally:
            conn.close()

    @app.get("/sectors", dependencies=[RequireSession])
    def sectors_page(request: Request, as_of: date | None = None):
        from ..app.queries import sectors as sector_queries

        conn = pool.connect()
        try:
            day = as_of or _shanghai_today(clock)
            states = sector_queries.latest_states(conn, day)
            return _render(request, "sectors.html", {
                "states": to_json(states),
                "calls": to_json(sector_queries.open_calls(conn, as_of=day)),
            })
        finally:
            conn.close()

    @app.get("/api/v1/research/companies/{symbol}", dependencies=[RequireSession])
    def company_research(symbol: str, as_of: str | None = None, period: str | None = None):
        from ..company_products import company_report
        from ..issuer_review import baseline
        with closing(pool.connect()) as conn:
            try:
                stamp = as_of or clock.now().isoformat()
                return dict(company_report(conn, symbol, stamp, period), baseline=baseline(conn, symbol, stamp, period))
            except ValueError as exc:
                raise AppError("invalid_report_period", str(exc)) from exc

    @app.get("/api/v1/research/evidence", dependencies=[RequireSession])
    def research_evidence(as_of: str | None = None, industry: str | None = None, segment: str | None = None,
                          symbol: str | None = None, period: str | None = None):
        from ..app.queries.industries import company_evidence_cards
        with closing(pool.connect()) as conn:
            try:
                return company_evidence_cards(conn, as_of or clock.now().isoformat(), industry=industry,
                                              segment=segment, symbol=symbol, period=period)
            except ValueError as exc:
                raise AppError("invalid_evidence_filter", str(exc)) from exc

    @app.get("/api/v1/research/data-health", dependencies=[RequireSession])
    def research_health(as_of: str | None = None):
        from ..app.queries.research import source_health
        from ..research_sources import SOURCES

        cutoff = as_of or clock.now().isoformat()
        with closing(pool.connect()) as conn:
            return [source_health(conn, sid, cutoff) for sid in SOURCES]

    from ..app.queries.industries import REPORTS
    from ..app.queries.research_board import attach_local_topics, research_board, review_summary
    from ..research_reports import REVIEW_LABELS, disclosure_summary
    from ..research_strategy import EDITIONS, edition_at

    @app.get("/api/v1/research/overview", dependencies=[RequireSession])
    def overview_api(as_of: str | None = None):
        with closing(pool.connect()) as conn:
            return research_board(conn, journal_cutoff(as_of))

    def research_context(cutoff, industry=None, report=None):
        from ..macro_models import load_research_registry

        topics = journal_topics(cutoff)
        with closing(pool.connect()) as conn:
            board = research_board(conn, cutoff, industry=industry, industry_report=report)
            attach_local_topics(conn, board, topics)
        return {
            "board": board, "topics": topics, "labels": REVIEW_LABELS, "disclosure_summary": disclosure_summary,
            "day": now_shanghai(cutoff).date(),
            "cutoff": now_shanghai(cutoff).isoformat(timespec="seconds"),
            "definitions": load_research_registry().definitions,
        }

    @app.get("/research", dependencies=[RequireSession])
    def research_overview(request: Request, as_of: str | None = None):
        from ..industry_profiles import load_industry_profiles

        context = research_context(journal_cutoff(as_of))
        context["profiles"] = load_industry_profiles().profiles.values()
        groups = {}
        for task in context["board"]["tasks"]:
            groups.setdefault(task["status"], []).append(task)
        context["task_groups"] = groups
        return _render(request, "research_overview.html", context)

    def read_industry(industry, as_of, segment, symbol, period):
        cutoff = journal_cutoff(as_of)
        # The original three reports predate the versioned mandate catalog.
        visible = (edition_at(cutoff) or EDITIONS[0])["industries"]
        if industry not in visible or industry not in REPORTS:
            raise AppError("not_found", "unknown research industry at cutoff", http_status=404)
        with closing(pool.connect()) as conn:
            options = {}
            if any((segment, symbol, period)):
                if industry == "electronics" and not (symbol or period):
                    options = {"segment": segment}
                elif industry == "consumer":
                    options = {"segment": segment, "symbol": symbol, "period": period}
                else:
                    raise AppError("invalid_research_scope", "unsupported scoped report")
            try:
                return REPORTS[industry](conn, cutoff.isoformat(), **options)
            except ValueError as exc:
                raise AppError("invalid_research_scope", str(exc)) from exc

    @app.get("/api/v1/research/industries/{industry}", dependencies=[RequireSession])
    def industry_api(industry: str, as_of: str | None = None, segment: str | None = None,
                     symbol: str | None = None, period: str | None = None):
        # Keep the original API's UTC end-of-day convention. HTML navigation uses Shanghai days.
        stamp = _as_of(as_of).isoformat() if as_of else None
        return read_industry(industry, stamp, segment, symbol, period)

    @app.get("/research/watchlist/{slug}", dependencies=[RequireSession])
    def watchlist_page(request: Request, slug: str, as_of: str | None = None):
        cutoff = journal_cutoff(as_of)
        topic = journal_topics(cutoff).get(slug)
        if topic is None:
            raise AppError("not_found", "unknown research topic", http_status=404)
        return _render(request, "watchlist.html", {
            "topic": topic, "day": now_shanghai(cutoff).date(), "cutoff": min(clock.now(), cutoff).isoformat(),
        })

    def compare_input(raw):
        from ..opportunities import compare
        from ..research_pools import read_json
        try:
            return compare(read_json(raw))
        except (ValueError, TypeError) as exc:
            raise AppError("invalid_comparison", str(exc)) from exc

    @app.get("/research/opportunities", dependencies=[RequireSession])
    def opportunity_form(request: Request):
        return _render(request, "opportunities.html", {"rows": None, "comparison": ""})

    @app.post("/research/opportunities", dependencies=[RequireSession])
    async def opportunity_result(request: Request):
        form = await request.form()
        entries = form.getlist("comparison")
        if len(entries) != 1 or not isinstance(entries[0], str):
            raise AppError("invalid_comparison", "expected one comparison text")
        raw = entries[0]
        try:
            rows = compare_input(raw)
        except AppError as exc:
            response = _render(request, "opportunities.html", {"rows": None, "comparison": raw, "error": exc.message})
            response.status_code = exc.http_status
            return response
        return _render(request, "opportunities.html", {"rows": rows, "comparison": raw})

    @app.post("/api/v1/research/opportunities", dependencies=[RequireSession])
    async def compare_opportunities(request: Request):
        # Parse once with the same duplicate-key and numeric checks as the CLI.
        return compare_input(await request.body())

    def local_research_cutoff(as_of):
        if config.demo or allow_remote:
            raise AppError("not_found", "research pools require a local console", http_status=404)
        return journal_cutoff(as_of)

    @app.get("/research/pools", dependencies=[RequireSession])
    def research_pools(request: Request, as_of: str | None = None):
        from ..research_pools import queue
        cutoff = local_research_cutoff(as_of)
        with closing(pool.connect()) as conn:
            cards = queue(conn, cutoff)
        return _render(request, "research_pools.html", {"cards": cards, "cutoff": cutoff})

    @app.get("/research/reviews", dependencies=[RequireSession])
    def research_reviews(request: Request, as_of: str | None = None):
        from ..research_cycle import reviews
        cutoff = local_research_cutoff(as_of)
        with closing(pool.connect()) as conn:
            items = reviews(conn, cutoff.isoformat())
        items.sort(key=lambda row: (row["outcome"] != "pending", not row["evidence"]["hypothesis_hits"]))
        return _render(request, "research_reviews.html", {"items": items, "cutoff": cutoff})

    @app.get("/research/reviews/{item_id}", dependencies=[RequireSession])
    def research_original(item_id: str, as_of: str | None = None):
        from ..research_cycle import original
        cutoff = local_research_cutoff(as_of)
        with closing(pool.connect()) as conn:
            try:
                return original(conn, item_id, cutoff.isoformat())
            except ValueError as exc:
                raise AppError("invalid_review", str(exc), http_status=404) from exc

    @app.get("/research/{industry}", dependencies=[RequireSession])
    def industry_page(request: Request, industry: str, as_of: str | None = None, segment: str | None = None,
                      symbol: str | None = None, period: str | None = None):
        cutoff = journal_cutoff(as_of)
        report = read_industry(industry, cutoff.isoformat(), segment, symbol, period)
        context = research_context(cutoff, industry, report)
        context.update(
            report=report, industry=industry,
            industries=(edition_at(cutoff) or EDITIONS[0])["industries"],
            sector=context["board"]["industries"].get(industry), selected_segment=segment,
            selected_symbol=symbol,
        )
        return _render(request, "research.html", context)

    @app.get("/api/v1/macro/series", dependencies=[RequireSession])
    def api_macro_series() -> dict[str, object]:
        conn = pool.connect()
        try:
            return to_json(macro_queries.list_series(conn))
        finally:
            conn.close()

    @app.get("/api/v1/macro/series/{series_id}", dependencies=[RequireSession])
    def api_macro_series_detail(series_id: str, as_of: str | None = None) -> dict[str, object]:
        conn = pool.connect()
        try:
            day = as_of or _shanghai_today(clock).isoformat()
            try:
                return to_json(macro_queries.series_detail(conn, series_id, day))
            except KeyError as exc:
                raise AppError("macro_validation_failed", str(exc), http_status=422) from exc
        finally:
            conn.close()

    @app.get("/api/v1/macro/state", dependencies=[RequireSession])
    def api_macro_state(as_of: str | None = None) -> dict[str, object]:
        conn = pool.connect()
        try:
            return to_json(macro_queries.state(conn, as_of))
        finally:
            conn.close()

    @app.get("/api/v1/macro/transmission", dependencies=[RequireSession])
    def api_macro_transmission(market: str, as_of: str | None = None) -> dict[str, object]:
        conn = pool.connect()
        try:
            return to_json(macro_queries.transmission(conn, market, as_of))
        finally:
            conn.close()

    @app.get("/api/v1/macro/scenarios", dependencies=[RequireSession])
    def api_macro_scenarios(status: str | None = None) -> dict[str, object]:
        conn = pool.connect()
        try:
            return to_json(macro_queries.scenarios(conn, status))
        finally:
            conn.close()

    app.mount("/static", StaticFiles(directory=str(_WEB_DIR / "static")), name="static")
    return app
