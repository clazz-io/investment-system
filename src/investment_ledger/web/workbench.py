"""Opt-in loopback workbench. Only the existing command service may persist a change."""

import secrets
import sqlite3
from contextlib import ExitStack, closing
from dataclasses import dataclass
from threading import Lock
from time import monotonic

from fastapi import HTTPException, Request
from starlette.datastructures import UploadFile
from starlette.concurrency import run_in_threadpool

from ..app.commands.cockpit import command
from ..app.errors import AppError
from ..app.queries.research_view import read_view
from ..app.uow import connect_readonly
from ..company_registry import listing, mappings
from ..db import account_reference, connect
from ..financial_facts import METRICS
from ..research_store import Book, digest, encode
from .deps import DatabasePool
from .research_forms import ACTIONS, payload
from .security import SESSION_COOKIE, hash_token
from .valuation_form import valuation_options


@dataclass(frozen=True)
class Candidate:
    owner: str
    action: str
    params: dict
    raw: bytes | None
    confirmation: str
    security: str
    account: str
    expires: float

    @property
    def size(self):
        return len(self.raw or b"") + len(encode(self.params).encode())


class Previews:
    """Short-lived, bounded and process-local. Reuse the ticket as the receipt key."""

    def __init__(self):
        self.entries = {}
        self.lock = Lock()

    def _expire(self):
        t = monotonic()
        for key in list(self.entries):
            if self.entries[key].expires <= t:
                del self.entries[key]

    def put(self, value):
        with self.lock:
            self._expire()
            key = secrets.token_hex(24)
            while (
                len(self.entries) >= 32
                or sum(e.size for e in self.entries.values()) + value.size > 64 << 20
            ):
                del self.entries[next(iter(self.entries))]
            self.entries[key] = value
            return key

    def get(self, key, owner, confirmation):
        with self.lock:
            self._expire()
            candidate = self.entries.get(key)
            if not candidate or candidate.owner != owner:
                raise HTTPException(409, "预览已失效，请在原会话重新预览")
            if candidate.confirmation != confirmation:
                raise HTTPException(409, "预览摘要不一致")
            return candidate


def _options(book, ledger, security, account, run_id, thesis_id, hypothesis):
    directory = list(mappings(book, book.at))
    selected = next((m for m in directory if m["security_id"] == security), None)
    if security and not selected:
        raise ValueError("请选择已核验的证券")
    if not security and (run_id or thesis_id):
        raise ValueError("请先选择证券")
    accounts = [
        r[1] or account_reference(r[0])
        for r in ledger.execute(
            "SELECT account_id, account_ref FROM accounts ORDER BY created_at, account_id"
        )
    ]
    if account and account not in accounts:
        raise ValueError("账户不可用")
    evidence = book.rows("evidence")
    context = dict(
        security=security,
        account=account,
        accounts=accounts,
        selected=selected,
        directory=directory,
        run_id=run_id,
        metrics=METRICS,
        witnesses=[],
        subjects=[],
        thesis_id=thesis_id,
    )
    subjects = list(evidence)
    if selected:
        cid = selected["company_id"]
        facts = book.rows("facts", cid)
        markets = [m for m in book.rows("market", cid) if m["data"]["security_id"] == security]
        subjects += facts + markets
        theses = {t["ref"]["object_id"]: t for t in book.rows("thesis", cid)}
        items = []
        for item in book.rows("item", cid):
            decision = book.get("feedback", item["ref"]["object_id"], False)
            base = item["data"]["base"]
            items.append(dict(item, head=theses[base["object_id"]], previous=decision))
        old = theses.get(thesis_id)
        if thesis_id and not old:
            raise ValueError("所选逻辑与公司不匹配")
        keys = old["data"]["hypotheses"] if old else []
        h = (
            next((h for h in keys if h["key"] == hypothesis), None)
            if hypothesis
            else (keys[0] if keys else None)
        )
        if hypothesis and not h:
            raise ValueError("请核对假设版本")
        context.update(
            theses=theses,
            old=old,
            hypothesis=h or {},
            items=items,
            facts=facts,
            markets=markets,
            shares=[m for m in directory if m["company_id"] == cid],
            valuation=valuation_options(book, security, run_id or None),
        )
    for row in sorted(subjects, key=lambda r: r["recorded_at"], reverse=True):
        status = book.decision(row["ref"])[0]
        context["subjects"].append(dict(row, status=status))
        if row["ref"]["object_type"] == "evidence" and status == "verified":
            context["witnesses"].append(row)
    return context


def _impact(book, action, params):
    """Identify references for review without simulating an approval or changing state."""
    cid = params.get("company_id")
    if action == "verify":
        target = (params["kind"], params["id"])
        cid = book.get(*target)["data"].get("company_id")
    elif action == "feedback":
        if "revision" not in params:
            return []
        cid = params["revision"]["company_id"]
    elif action == "market-import":
        cid = listing(book, params["security_id"], book.at)["company_id"]
    elif action not in ("thesis-import", "facts-import"):
        return []
    if cid:
        # A newly registered counter-thesis or A/H quote may change eligibility
        # even though the frozen graph cannot reference an input created later.
        return [
            (r["data"]["identity"]["code"], r["data"]["analysis_level"], r["data"]["valuation_at"])
            for r in book.latest_runs(cid)
            if action not in ("thesis-import", "feedback") or r["data"]["analysis_level"] == "L2"
        ]
    # Include indirect references such as original -> thesis -> L2 run.
    # Start with all versions because the target may be a correction.
    return book.conn.execute(
        """WITH RECURSIVE affected(kind,oid,version) AS (
               SELECT kind,oid,version FROM research_versions WHERE kind=? AND oid=? AND recorded_at<=?
               UNION
               SELECT l.kind,l.oid,l.version FROM research_links l JOIN affected a
                 ON (l.child_type,l.child_id,l.child_version)=(a.kind,a.oid,a.version)
           )
           SELECT json_extract(r.body,'$.identity.code'),json_extract(r.body,'$.analysis_level'),
                  json_extract(r.body,'$.valuation_at')
           FROM affected JOIN research_versions r USING(kind,oid,version)
           WHERE r.kind='run' AND r.recorded_at<=? AND json_extract(r.body,'$.historical')=0
           ORDER BY r.seq DESC""",
        (*target, book.at, book.at),
    ).fetchall()


def install_workbench(app, session, render, principal, clock, db_path, research_path, resolve_account):
    principal.authorize("confirm")
    previews = Previews()
    research_path = research_path.resolve()
    split = db_path.resolve() != research_path

    def owner(request):
        return hash_token(request.cookies[SESSION_COOKIE])

    def view(request, data, code=200):
        response = render(request, "workbench.html", dict(actions=ACTIONS, **data))
        # Chromium sends Origin: null on form POSTs from no-referrer pages.
        # Keep the strict origin check and suppress referrers to every other site.
        response.headers["Referrer-Policy"] = "same-origin"
        response.status_code = code
        return response

    def error(request, exc):
        if isinstance(exc, AppError):
            status, message = exc.http_status, exc.message
        elif isinstance(exc, (sqlite3.Error, OSError, TimeoutError)):
            status, message = 503, "数据库或原件暂不可用，请检查后重新预览"
        else:
            status = 409 if str(exc) == "version_conflict" else 400
            message = str(exc) if isinstance(exc, ValueError) else "请核对必填字段及其版本"
        if status == 409:
            message = "预览或引用已经变化，请刷新资料后重新预览"
        return view(request, dict(error=message), status)

    errors = (
        AppError,
        ValueError,
        KeyError,
        TypeError,
        ArithmeticError,
        sqlite3.Error,
        OSError,
        TimeoutError,
    )

    @app.get("/research/workbench", dependencies=[session])
    def workbench(
        request: Request,
        security: str = "",
        account: str = "",
        run_id: str = "",
        thesis_id: str = "",
        hypothesis: str = "",
    ):
        try:
            with (
                closing(DatabasePool(research_path).connect()) as conn,
                closing(DatabasePool(db_path).connect()) as ledger,
            ):
                data = _options(
                    Book(conn, clock.now()), ledger, security, account, run_id, thesis_id, hypothesis
                )
            return view(request, data)
        except errors as exc:
            return error(request, exc)

    def preview(request, fields, raw):
        action = fields["action"]
        if (action == "evidence-import") != bool(raw):
            raise ValueError("只有登记原件时需要上传非空文件")
        with (
            closing(DatabasePool(research_path).connect()) as conn,
            closing(DatabasePool(db_path).connect()) as ledger,
        ):
            book = Book(conn, clock.now())
            params = payload(book, fields, resolve_account)
            plan = command(
                conn,
                action,
                params,
                ledger=ledger if split else conn,
                principal=principal,
                raw=raw,
                clock=clock,
            )
            impact = _impact(read_view(book), action, params)
            subject = book.exact(plan["computed_result"]["subject_ref"]) if action == "verify" else None
            if subject:
                subject["status"] = book.decision(subject["ref"])[0]
                if params["kind"] == "market" and subject["data"]["security_id"] != fields["security"]:
                    raise ValueError("所选行情与证券不匹配")
            evidence = book.get("evidence", params["evidence_id"]) if params.get("evidence_id") else None
            primary = book.exact(params["primary_thesis_ref"]) if params.get("primary_thesis_ref") else None
            if action == "feedback":
                card = book.get("item", params["item_id"])
                evidence = book.exact(card["data"]["proof"]["subject_ref"])
                primary = book.exact(params.get("rebase_ref", card["data"]["base"]))
        candidate = Candidate(
            owner(request),
            action,
            params,
            raw,
            plan["confirmation_digest"],
            fields.get("security", ""),
            fields.get("account", ""),
            monotonic() + 900,
        )
        ticket = previews.put(candidate)
        return view(
            request,
            dict(
                ticket=ticket,
                plan=plan,
                action=action,
                impact=impact,
                form=fields,
                subject=subject,
                witness=evidence,
                primary=primary,
                sha=digest(raw) if raw else None,
            ),
        )

    @app.post("/research/workbench/preview", dependencies=[session])
    async def preview_route(request: Request):
        if request.headers.get("content-type", "").split(";")[0] not in (
            "application/x-www-form-urlencoded",
            "multipart/form-data",
        ):
            raise HTTPException(415)
        try:
            async with request.form(max_files=1, max_fields=160) as form:
                if len(form.multi_items()) != len(form) or len(form) > 160:
                    raise ValueError("请勿重复提交字段")
                fields = dict(form)
                original = fields.pop("original", None)
                fields.pop("csrf", None)
                if any(not isinstance(v, str) or len(v) > 16384 for v in fields.values()):
                    raise ValueError("字段超长或类型无效")
                if original is not None and not isinstance(original, UploadFile):
                    raise ValueError("请选择原始文件")
                raw = await original.read((32 << 20) + 1) if original else None
            return await run_in_threadpool(preview, request, fields, raw)
        except errors as exc:
            return error(request, exc)

    def save(request, key, item):
        with ExitStack() as stack:
            if not research_path.is_file():
                raise ValueError("研究库不可用")
            conn = stack.enter_context(closing(connect(research_path)))
            ledger = stack.enter_context(closing(connect_readonly(db_path))) if split else conn
            receipt = command(
                conn,
                item.action,
                item.params,
                ledger=ledger,
                principal=principal,
                clock=clock,
                confirm=item.confirmation,
                key=key,
                raw=item.raw,
            )
        return view(
            request, dict(receipt=receipt, action=item.action, security=item.security, account=item.account)
        )

    @app.post("/research/workbench/confirm", dependencies=[session])
    async def confirm_route(request: Request):
        if request.headers.get("content-type", "").split(";")[0] != "application/x-www-form-urlencoded":
            raise HTTPException(415)
        form = await request.form()
        if set(form) != {"csrf", "digest", "ticket"} or len(form.multi_items()) != 3:
            raise HTTPException(400, "确认表单无效")
        key = form["ticket"]
        item = previews.get(key, owner(request), form["digest"])
        try:
            return await run_in_threadpool(save, request, key, item)
        except errors as exc:
            return error(request, exc)
