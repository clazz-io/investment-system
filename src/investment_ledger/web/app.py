"""FastAPI application factory. Imported lazily by ``ledger web`` so the core
package stays usable without the ``[web]`` extra."""
from __future__ import annotations

from contextlib import closing
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from ..app.calendar import now_shanghai
from ..app.dto import to_json
from ..app.errors import AppError
from ..app.ports import SystemClock
from ..app.queries import dashboard as dashboard_queries
from ..app.queries import health as health_queries
from ..app.queries import portfolios as portfolio_queries
from ..app.queries import audit as audit_queries
from ..app.queries import macro as macro_queries
from ..app.queries.review_queue import review_queue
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

_REVIEW_QUEUES = {"manual": "人工复核", "event": "研究事件"}
_REVIEW_STATES = {
    "pending": "待处理",
    "needs_followup": "继续跟进",
    "completed": "已完成",
    "closed": "已关闭",
    "due": "当日到期",
    "overdue": "已逾期",
}


def display_number(value):
    from decimal import Decimal

    if value is None:
        return "未知"
    n = Decimal(value)
    return value if n and abs(n) < Decimal("0.0001") else format(n, ".4f").rstrip("0").rstrip(".")


_COCKPIT_LABELS = {
    "unknown": "未知",
    "draft": "草稿",
    "supported": "有证据支持",
    "challenged": "存在反例",
    "falsified": "已证伪",
    "closed": "已关闭",
    "active_unverified": "待核验",
    "verified": "已核验",
    "unverified": "未核验",
    "rejected": "已拒绝",
    "revoked": "已撤销",
    "conflict": "证据冲突",
    "reviewed": "已审核",
    "withdrawn": "已撤回",
    "confirmed_support": "已确认支持",
    "confirmed_challenge": "已确认反例",
    "correction": "已更正",
    "irrelevant": "不相关",
    "needs_followup": "继续跟进",
    "insufficient_evidence": "证据不足",
    "ordinary_nonfinancial": "一般非金融企业",
    "research": "研究中",
    "discovery": "发现",
    "screening": "初筛",
    "candidate_review": "候选复核",
    "archived": "已归档",
    "annual": "年度",
    "ttm": "滚动十二个月",
    "snapshot_missing": "缺账户快照",
    "snapshot_stale": "快照已过期",
    "unsupported_account_coverage": "账户含未支持的市场或币种",
    "unverified_account": "账户未核实",
    "unreconciled_account": "账户未对平",
    "unknown_or_retrospective": "历史覆盖不足",
    "incomplete_marks": "行情或权重不完整",
    "statement_mark_mismatch": "估值与账单市值有差异",
    "reconstructed_not_reconciled": "重建数量待对账",
    "identity_unverified": "身份未核验",
    "identity_unavailable": "身份不可用",
    "material_counterexample_or_review": "存在重大反例或复核项",
    "no_L2": "无情景估值",
    "primary_thesis_missing": "缺主逻辑",
    "different_primary_thesis": "主逻辑与估值不一致",
    "unresolved_review": "存在未完成复核",
    "valuation_review_required": "估值待复核",
    "valuation_missing": "无可用估值",
    "no_current_valuation": "无当前可用估值",
    "thesis_review_required": "投资逻辑待复核",
    "calendar_changed": "交易日历变更",
    "evidence_unverified": "关键证据待核验",
    "unsupported_model": "当前模型未覆盖",
    "security_pe_diluted": "稀释 PE",
    "ev_ebitda": "EV / EBITDA",
    "fcff_yield": "企业自由现金流收益率",
    "fair_price": "每股内在价值",
    "margin": "安全边际",
    "upside": "上涨空间",
    "terminal_share": "终值占比",
    "operating_ev": "经营企业价值",
    "ordinary_equity": "普通股权益",
    "sensitivity": "敏感性",
    "share_counts_changed": "股类在外股数变更",
    "share_classes_changed": "股类或股权版本变更",
    "conflicting_close": "同一时点收盘价冲突",
    "unsupported_rights": "股类经济权利不适用",
    "issuer_market_cap": "集团总市值",
    "market_ev": "市场企业价值",
    "fcfe_yield": "股权自由现金流收益率",
    "market_context_stale": "市场数据过期，日历或报价待核对",
    "dependency_changed": "依赖版本已变化",
    "historical": "历史分析",
    "new_financial_data": "财务数据有更新",
    "evidence_unavailable": "证据不可用",
    "market_evidence_unavailable": "行情证据不可用",
    "new_market_data": "行情有更新",
    "revenue": "收入",
    "cost": "营业成本",
    "operating_cash": "经营现金流净额",
    "capex": "资本开支",
    "ordinary_profit": "普通股股东利润",
    "weighted_basic_shares": "加权平均普通股股数",
    "cash_interest_paid": "现金利息支出",
    "debt_cash_proceeds": "借款现金流入",
    "debt_principal_cash_repaid": "现金偿还本金",
    "adjustments": "其他调整",
    "non_operating_assets": "非经营资产",
    "debt": "债务",
    "minority": "少数股东权益",
    "other_senior_claims": "其他优先权利",
    "book_proxy": "账面代理",
    "estimated_economic": "经济价值估计",
    "bear": "悲观",
    "base": "基准",
    "bull": "乐观",
    "security_pe_basic": "证券基本 PE",
    "issuer_blended_pe": "集团混合 PE",
    "gross_margin": "毛利率",
    "cash_after_capex": "经营现金减资本开支",
    "fcfe": "FCFE",
    "missing or incomparable inputs": "输入缺失或不可比",
}


def cockpit_label(code):
    if isinstance(code, str) and code.startswith("cases."):
        return " · ".join(_COCKPIT_LABELS.get(part,part) for part in code.split(".")[1:])
    return _COCKPIT_LABELS.get(code, code)


def local_instant(stamp):
    return now_shanghai(datetime.fromisoformat(stamp)).strftime("%Y-%m-%d %H:%M:%S")


_templates.env.filters.update(
    display_number=display_number, cockpit_label=cockpit_label, local_instant=local_instant
)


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
    research_write: bool = False,
    allow_remote: bool = False,
    demo: bool = False,
    disable_cockpit: bool = False,
    research_db: Path | None = None,
    remote_accounts: tuple = (),
    remote_host: str | None = None,
    token_path: Path | None = None,
    secret_path: Path | None = None,
    secret_env: str | None = None,
    bootstrap_token: str | None = None,
) -> FastAPI:
    allowed_hosts = {f"{host}:{port}", host}
    if host == "127.0.0.1":
        allowed_hosts.add("localhost")
        allowed_hosts.add(f"localhost:{port}")
    from ..boundaries import Principal
    from ..research_pools import read_json

    if demo and allow_remote:
        raise ValueError("choose a single profile")
    profile = "demo" if demo else "remote_restricted" if allow_remote else "local_private"
    if research_write and (
        profile != "local_private" or read_only or disable_cockpit
        or host not in {"localhost", "127.0.0.1", "::1"}
    ):
        raise ValueError("research workbench requires a local private writer")
    principal = Principal(
        profile, "remote" if allow_remote else "demo" if demo else "local", tuple(remote_accounts)
    )
    import re

    if remote_host and not allow_remote:
        raise ValueError("TLS proxy is available only on a restricted instance")
    if allow_remote and any(not re.fullmatch("acc_[a-f0-9]{8}", x) for x in remote_accounts):
        raise ValueError("invalid remote account reference")
    if remote_host:
        allowed_hosts = {remote_host}
    public = {
        ("GET", path)
        for path in ("/login", "/healthz", "/static/style.css", "/static/login.js", "/static/app.js")
    }
    public.add(("POST", "/api/v1/session"))
    prefix = "" if profile == "local_private" else profile + "-"
    if research_write:
        prefix = "research-writer-"
    config = WebConfig(
        db_path=db_path,
        allowed_hosts=frozenset(allowed_hosts),
        read_only=read_only or demo or allow_remote,
        demo=demo,
        profile=profile,
    )
    pool = DatabasePool(db_path)
    sessions = SessionManager(
        load_signing_key(secret_path or (db_path.parent / (prefix + "web-secret")), env_value=secret_env)
        + profile.encode() + (b"-writer" if research_write else b"")
    )
    if bootstrap_token is None:
        bootstrap_token = TokenFile(token_path or (db_path.parent / (prefix + "web-token"))).ensure()
    token_hash = hash_token(bootstrap_token)
    clock = SystemClock()

    app = FastAPI(title="Investment Ledger", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.config = config
    app.state.token_hash = token_hash

    _login_attempts: dict[str, int] = {}

    @app.middleware("http")
    async def security_baseline(request: Request, call_next):
        import secrets

        request.state.request_id = secrets.token_hex(12)

        def refuse(status, code):
            return JSONResponse(
                {"code": code, "request_id": request.state.request_id},
                status_code=status,
                headers=SECURITY_HEADERS,
            )

        authority = request.headers.get("host", "")
        if not host_allowed(authority, config.allowed_hosts):
            return refuse(403, "forbidden_origin")
        target = (request.method, request.scope["path"])
        if not research_write and target[1].startswith("/research/workbench"):
            return refuse(404, "workbench_disabled")
        if disable_cockpit and (
            target[1] == "/research" or target[1].startswith(("/research/", "/api/v1/research/"))
        ):
            return refuse(404, "cockpit_disabled")
        if profile != "local_private" and target == ("GET", "/"):
            try:
                actor = await require_session(request, sessions)
            except HTTPException:
                return refuse(401, "unauthenticated")
            if actor != principal.actor:
                return refuse(403, "forbidden")
            return JSONResponse(
                {
                    "profile": profile,
                    "accounts": list(principal.accounts) if allow_remote else [],
                    "summary": "/api/v1/summary" if allow_remote else None,
                },
                headers=SECURITY_HEADERS,
            )
        if profile != "local_private" and target not in public:
            if target != ("GET", "/api/v1/summary") or demo:
                return refuse(404, "not_available_in_remote_mode")
        if request.method != "GET":
            if request.headers.get("sec-fetch-site") == "cross-site":
                return refuse(403, "forbidden_origin")
            origin = request.headers.get("origin")
            if origin is not None and origin != f"{request.url.scheme}://{authority}":
                return refuse(403, "forbidden_origin")
            limit = 8192 if target[1] == "/api/v1/session" else 2 << 20
            if research_write and target == ("POST", "/research/workbench/preview") and (
                request.headers.get("content-type", "").startswith("multipart/form-data;")
            ):
                limit = (32 << 20) + 65536
            chunks = bytearray()
            async for chunk in request.stream():
                if len(chunks) + len(chunk) > limit:
                    return refuse(413, "input_too_large")
                chunks.extend(chunk)
            request._body = bytes(chunks)  # Replay only the bounded body to the ASGI app.
        if (
            request.method == "POST"
            and target[1] == "/research/opportunities"
            and request.headers.get("content-type", "").split(";")[0] != "application/x-www-form-urlencoded"
        ):
            return refuse(415, "unsupported_media_type")
        response = await call_next(request)
        for key, value in SECURITY_HEADERS.items():
            response.headers.setdefault(key, value)
        response.headers["X-Request-Id"] = request.state.request_id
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
                "request_id": request.state.request_id,
            },
            status_code=exc.http_status,
            media_type="application/problem+json",
        )

    async def actor_dep(request: Request) -> str:
        actor = await require_session(request, sessions)
        if actor != principal.actor:
            raise HTTPException(status_code=403)
        return actor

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
        if allow_remote:
            return {"status": "ok" if db_ok else "error"}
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
        try:
            payload = read_json(await request.body())
        except ValueError:
            raise AppError("invalid_input", "invalid login body") from None
        token = payload.get("token") if isinstance(payload, dict) else None
        if not isinstance(token, str) or hash_token(token) != token_hash:
            _login_attempts[client] += 1
            raise AppError("unauthenticated", "invalid token", http_status=401)
        _login_attempts[client] = 0
        cookie_value, csrf = sessions.issue(principal.actor)
        response = JSONResponse({"actor": principal.actor, "csrf_token": csrf})
        response.set_cookie(
            SESSION_COOKIE,
            cookie_value,
            max_age=SESSION_MAX_AGE_SECONDS,
            httponly=True,
            samesite="strict",
            secure=allow_remote,
            path="/",
        )
        response.set_cookie(
            CSRF_COOKIE,
            csrf,
            max_age=SESSION_MAX_AGE_SECONDS,
            httponly=False,
            samesite="strict",
            secure=allow_remote,
            path="/",
        )
        return response

    @app.get("/api/v1/summary", dependencies=[RequireSession])
    def restricted_summary(request: Request):
        account = request.query_params.get("account")
        try:
            principal.authorize("summary", account)
            if not account or len(request.query_params.multi_items()) != 1:
                raise PermissionError
            ident = _resolve_account(pool, account)
            with closing(pool.connect()) as conn:
                row = conn.execute(
                    "SELECT as_of_date,verification_status FROM account_snapshots "
                    "WHERE account_id=? ORDER BY as_of_date DESC LIMIT 1",
                    (ident,),
                ).fetchone()
            day = date.fromisoformat(row[0]).isoformat() if row else None
            return dict(account=account, snapshot_date=day, verified=bool(row and row[1] == "verified"))
        except (PermissionError, AppError, ValueError, OSError, sqlite3.Error):
            raise HTTPException(404) from None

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
        if config.demo or allow_remote or disable_cockpit:
            return {}
        cutoff = min(clock.now(), cutoff)
        topics = visible_topics(db_path, cutoff)
        if topics:
            from ..app.calendar import register_utc_clock
            from ..research_store import stamp

            with closing(research_pool.connect()) as conn:
                register_utc_clock(conn)
                for topic in topics.values():
                    topic["imports"] = [
                        dict(r)
                        for r in conn.execute(
                            """SELECT pool, version FROM research_pool_versions
                               WHERE source=? AND utc_instant(recorded_at)<=? ORDER BY pool,version""",
                            (topic["source"], stamp(cutoff)),
                        )
                    ]
        return topics

    def _render(request: Request, template: str, context: dict[str, object]):
        context.setdefault("demo", config.demo)
        context.setdefault("can_write", research_write)
        context.setdefault("read_only", config.read_only)
        context.setdefault("research_disabled", disable_cockpit)
        context.setdefault("local_research", not (config.demo or allow_remote or disable_cockpit))
        return _templates.TemplateResponse(request, template, context)

    from ..app.queries import cockpit as cockpit_queries
    from ..research_store import Book, cutoff as research_time

    research_pool = DatabasePool(research_db) if research_db and not (allow_remote or demo) else pool
    if research_write:
        from .workbench import install_workbench

        install_workbench(
            app, RequireSession, _render, principal, clock, db_path, research_db or db_path,
            lambda ref: _resolve_account(pool, ref),
        )

    def read_cockpit(as_of, query, *args):
        from contextlib import ExitStack

        principal.authorize("read")
        with ExitStack() as resources:
            conn = resources.enter_context(closing(research_pool.connect()))
            if query in (cockpit_queries.cockpit, cockpit_queries.portfolio):
                ledger = conn if research_pool is pool else resources.enter_context(closing(pool.connect()))
                args = (ledger, *args)
            try:
                return query(Book(conn, research_time(as_of, clock.now())), *args)
            except (ValueError, KeyError) as exc:
                raise AppError("invalid_research_query", str(exc)) from exc

    @app.get("/api/v1/research/filings/{document_id}", dependencies=[RequireSession])
    def check_filing(document_id: str, as_of: str | None = None):
        return read_cockpit(as_of, cockpit_queries.filing_check, document_id)

    @app.get("/research/filings", dependencies=[RequireSession])
    def filing_page(request: Request, as_of: str | None = None, document_id: str | None = None):
        def view(book):
            data = dict(as_of=book.at, filings=cockpit_queries.filings(book), result=None, error=None)
            if document_id:
                try:
                    data["result"] = cockpit_queries.filing_check(book, document_id)
                except (ValueError, KeyError, OSError):
                    data["error"] = "当前版本、核验或原件检查未通过。请核对截止时点与归档记录。"
            return data
        return _render(request, "research_filings.html", read_cockpit(as_of, view))

    @app.get("/api/v1/research/company-profiles/{security_id}", dependencies=[RequireSession])
    def api_company_profile(security_id: str, as_of: str | None = None):
        return read_cockpit(as_of, cockpit_queries.company, security_id)

    @app.get("/research/companies/{security_id}", dependencies=[RequireSession])
    def company_detail(request: Request, security_id: str, as_of: str | None = None):
        return _render(
            request, "company_detail.html", dict(company=api_company_profile(security_id, as_of))
        )

    @app.get("/api/v1/research/valuations", dependencies=[RequireSession])
    def valuations(as_of: str | None = None):
        return read_cockpit(as_of, cockpit_queries.valuation_rows)

    @app.get("/api/v1/research/pools", dependencies=[RequireSession])
    @app.get("/api/v1/research/opportunity-list", dependencies=[RequireSession])
    def opportunity_list(
        as_of: str | None = None, q: str = "", unique: bool = False, order: str = "pool", page: int = 1
    ):
        return read_cockpit(as_of, cockpit_queries.opportunities, q, unique, order, page)

    @app.get("/api/v1/research/cockpit", dependencies=[RequireSession])
    def cockpit_view(
        account: str | None = None, as_of: str | None = None, queue: str = "all", status: str = "all"
    ):
        return read_cockpit(
            as_of, cockpit_queries.cockpit, _resolve_account(pool, account) if account else None, queue, status
        )

    @app.get("/api/v1/research/portfolio-review", dependencies=[RequireSession])
    def portfolio_read(account: str, as_of: str | None = None):
        return read_cockpit(as_of, cockpit_queries.portfolio, _resolve_account(pool, account), {})

    @app.get("/api/v1/research/today", dependencies=[RequireSession])
    def today_summary(
        account: str | None = None, as_of: str | None = None, queue: str = "all", status: str = "all",
        history_page: int = 1,
    ):
        return read_cockpit(
            as_of, cockpit_queries.cockpit, _resolve_account(pool, account) if account else None,
            queue, status, history_page,
        )

    @app.get("/api/v1/research/reviews", dependencies=[RequireSession])
    def manual_reviews(as_of: str | None = None):
        return read_cockpit(as_of, cockpit_queries.manual)

    @app.get("/api/v1/research/review-queue", dependencies=[RequireSession])
    def review_queue_view(as_of: str | None = None, queue: str = "all", status: str = "all"):
        return read_cockpit(as_of, review_queue, queue, status)

    @app.get("/research/sources/{evidence_id}/{version}", dependencies=[RequireSession])
    def evidence_bytes(evidence_id: str, version: int, as_of: str | None = None):
        from fastapi.responses import Response
        from ..research_store import original

        def locate(book):
            for r in book.rows("evidence", history=True):
                if r["ref"]["object_id"] == evidence_id and r["ref"]["version"] == version:
                    return original(book.conn, r["data"]["original_sha256"]).read_bytes()
            raise ValueError("original unavailable")

        return Response(
            read_cockpit(as_of, locate),
            media_type="application/octet-stream",
            headers={"Content-Disposition": 'attachment; filename="evidence.bin"'},
        )

    @app.get("/login")
    def login_page(request: Request):
        return _render(request, "login.html", {})

    def page_focus(account, as_of, queue="all", status="all", history_page=1):
        if not disable_cockpit:
            return today_summary(account, as_of, queue, status, history_page)
        try:
            at = research_time(as_of, clock.now())
        except ValueError as exc:
            raise AppError("invalid_date", "invalid cutoff") from exc
        with closing(pool.connect()) as ledger:
            data = (
                cockpit_queries.ledger_input(ledger, _resolve_account(pool, account), at)
                if account
                else None
            )
        return dict(as_of=at, portfolio=data)

    @app.get("/", dependencies=[RequireSession])
    def today_page(
        request: Request, as_of: str | None = None, account: str | None = None,
        queue: str = "all", status: str = "all", history_page: int = 1,
    ):
        focus = page_focus(account, as_of, queue, status, history_page)
        cutoff = datetime.fromisoformat(focus["as_of"])
        evidence_day = now_shanghai(cutoff).date()
        if cutoff < end_of_day(evidence_day):
            evidence_day -= timedelta(days=1)
        payload = _dashboard_json(account, evidence_day)
        if (
            not focus["portfolio"]
            or focus["portfolio"]["limitations"]
            or focus["portfolio"]["risk_status"] == "unknown"
        ):
            payload["risk"] = None
            if not focus["portfolio"] or not focus["portfolio"]["reconstructed"]:
                payload["positions"] = []
            else:
                for row in payload["positions"]:
                    row["weight"] = None
        with closing(research_pool.connect()) as conn:
            board = review_summary(conn, cutoff)
        return _render(
            request,
            "today.html",
            {
                "dashboard": payload,
                "focus": focus,
                "review_queues": _REVIEW_QUEUES,
                "review_states": _REVIEW_STATES,
                "topics": journal_topics(cutoff),
                "board": board,
                "day": now_shanghai(cutoff).date(),
                "labels": REVIEW_LABELS,
            },
        )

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
    def portfolio_page(request: Request, account_ref: str, as_of: str | None = None, history_page: int = 1):
        focus = page_focus(account_ref, as_of, history_page=history_page)
        as_of = now_shanghai(datetime.fromisoformat(focus["portfolio"]["ledger_cutoff"])).date()
        account_id = _resolve_account(pool, account_ref)
        conn = pool.connect()
        try:
            day = as_of or _shanghai_today(clock)
            holdings = portfolio_queries.holdings_at(conn, account_id, day)
            snapshot_date, position_rows = portfolio_queries.positions(conn, account_id, day, holdings=holdings)
            risk = portfolio_queries.risk_view(conn, account_id, day, holdings=holdings)
            position_rows = to_json(position_rows)
            if focus["portfolio"]["limitations"]:
                risk = None
                if not focus["portfolio"]["reconstructed"]:
                    position_rows = []
                for row in position_rows:
                    row["weight"] = None
            return _render(
                request,
                "portfolio.html",
                {
                    "focus": focus,
                    "account_ref": account_ref,
                    "snapshot_date": snapshot_date,
                    "positions": position_rows,
                    "as_of": day.isoformat(),
                    "holdings_status": holdings.status,
                    "risk": None if risk is None else to_json(risk),
                },
            )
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

        with closing(research_pool.connect()) as conn:
            try:
                stamp = as_of or clock.now().isoformat()
                return dict(company_report(conn, symbol, stamp, period), baseline=baseline(conn, symbol, stamp, period))
            except ValueError as exc:
                raise AppError("invalid_report_period", str(exc)) from exc

    @app.get("/api/v1/research/evidence", dependencies=[RequireSession])
    def research_evidence(as_of: str | None = None, industry: str | None = None, segment: str | None = None,
                          symbol: str | None = None, period: str | None = None):
        from ..app.queries.industries import company_evidence_cards

        with closing(research_pool.connect()) as conn:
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
        with closing(research_pool.connect()) as conn:
            return [source_health(conn, sid, cutoff) for sid in SOURCES]

    from ..app.queries.industries import REPORTS
    from ..app.queries.research_board import attach_local_topics, research_board, review_summary
    from ..research_reports import REVIEW_LABELS, disclosure_summary
    from ..research_strategy import EDITIONS, edition_at

    @app.get("/api/v1/research/overview", dependencies=[RequireSession])
    def overview_api(as_of: str | None = None):
        with closing(research_pool.connect()) as conn:
            return research_board(conn, journal_cutoff(as_of))

    def research_context(cutoff, industry=None, report=None):
        from ..macro_models import load_research_registry

        topics = journal_topics(cutoff)
        with closing(research_pool.connect()) as conn:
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
        with closing(research_pool.connect()) as conn:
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
    def opportunity_form(
        request: Request, as_of: str | None = None, q: str = "", order: str = "pool", page: int = 1
    ):
        saved = opportunity_list(as_of, q, True, order, page)
        return _render(request, "opportunities.html", {"rows": None, "comparison": "", "saved": saved})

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
        try:
            return datetime.fromisoformat(research_time(as_of, clock.now()))
        except ValueError as exc:
            raise AppError("invalid_date", "invalid cutoff") from exc

    @app.get("/research/pools", dependencies=[RequireSession])
    def research_pools(
        request: Request,
        as_of: str | None = None,
        q: str = "",
        unique: bool = False,
        page: int = 1,
        order: str = "pool",
    ):
        saved = opportunity_list(as_of, q, unique, order, page)
        return _render(
            request,
            "research_pools.html",
            dict(cards=saved["cards"], saved=saved, cutoff=local_research_cutoff(as_of)),
        )

    @app.get("/research/reviews", dependencies=[RequireSession])
    def research_reviews(
        request: Request, as_of: str | None = None, queue: str = "all", status: str = "all"
    ):
        result = review_queue_view(as_of, queue, status)
        return _render(
            request,
            "research_reviews.html",
            {"reviews": result, "review_queues": _REVIEW_QUEUES, "review_states": _REVIEW_STATES},
        )

    @app.get("/research/reviews/{item_id}", dependencies=[RequireSession])
    def research_original(item_id: str, as_of: str | None = None):
        from ..research_cycle import original
        cutoff = local_research_cutoff(as_of)
        with closing(research_pool.connect()) as conn:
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
