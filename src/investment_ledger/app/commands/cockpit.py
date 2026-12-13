"""Single preview / commit boundary for local R1 operations."""

import json
from contextlib import contextmanager
from decimal import localcontext

from ... import company_registry as registry
from ... import financial_facts as facts
from ...boundaries import LOCAL
from ...research_store import (
    Book,
    archive,
    canonical,
    cutoff,
    digest,
    encode,
    library,
    text,
)
from ...valuation_records import calculate, market_plan
from .. import audit
from ..errors import AppError
from ..ports import Actor, SystemClock
from ..uow import write_unit


@contextmanager
def snapshot(c):
    owned = not c.in_transaction
    if owned:
        c.execute("BEGIN")
    try:
        yield
    finally:
        if owned:
            c.rollback()


def prepare(book, cmd, p, raw, ledger):
    if cmd == "evidence-import":
        return [facts.source(book, p, raw)]
    if cmd == "verify":
        return [facts.verify_plan(book, p)]
    if cmd == "identity-review":
        return registry.identity(book, p)
    if cmd == "facts-import":
        return [facts.facts(book, p)]
    if cmd == "market-import":
        return [market_plan(book, p)]
    if cmd == "thesis-import":
        return [registry.thesis_plan(book, p)]
    if cmd == "review-open":
        base = book.get("thesis", p["thesis_id"])
        proof = facts.evidence(book, p["evidence_id"])
        if p.get("legacy_item"):
            from ...research_cycle import original

            old = original(book.conn, p["legacy_item"], book.at)
            if old["sha256"] != book.exact(proof["subject_ref"])["data"]["original_sha256"]:
                raise ValueError("legacy item differs")
        return [
            (
                "item",
                None,
                dict(
                    base=base["ref"],
                    proof=proof,
                    company_id=base["data"]["company_id"],
                    locator=text(p, "locator"),
                    reason=text(p, "reason"),
                    legacy_item=p.get("legacy_item"),
                ),
            )
        ]
    if cmd == "feedback":
        return registry.feedback(book, p)
    if cmd == "valuation-review":
        run = book.get("run", p["run_id"])
        if p["outcome"] not in ("reviewed", "rejected", "withdrawn"):
            raise ValueError("invalid outcome")
        return [("approval", p["run_id"], dict(run=run["ref"], note=text(p, "note"), outcome=p["outcome"]))]
    if cmd == "holding-review":
        from ..queries.cockpit import portfolio

        return [
            (
                "portfolio",
                None,
                portfolio(book, ledger, p["account"], p.get("primary", {}), p.get("historical", False)),
            )
        ]
    raise ValueError("unknown command")


def bundle(book, cmd, p, scope, raw, ledger):
    if cmd == "valuation-run":
        manifest, snaps, result = calculate(book, p)
        text(p, "review_note")
    else:
        plan = prepare(book, cmd, p, raw, ledger)
        manifest = dict(changes=plan)
        snaps = {}
        result = plan[-1][2]
    # A coarse optimistic lock also detects a newly inserted counter-thesis.
    heads = dict(
        research_seq=book.conn.execute("SELECT coalesce(max(seq),0) FROM research_versions").fetchone()[0],
        pool_count=book.conn.execute("SELECT count(*) FROM research_pool_seals").fetchone()[0],
        document_count=book.conn.execute("SELECT count(*) FROM documents").fetchone()[0],
    )
    value = dict(
        schema_version=1,
        canonicalization_version=1,
        analysis_mode="recorded_state",
        scope=scope,
        command_type=cmd,
        payload_hash=digest(p),
        input_manifest=manifest,
        candidate_snapshots={k: dict(content_hash=digest(v), content=v) for k, v in snaps.items()},
        computed_result=result,
        expected_heads=heads,
    )
    if cmd == "valuation-run":
        from ...valuation_dependencies import metric_status

        value["metric_status"] = metric_status(book, dict(manifest, result=result), snaps)
    return dict(value, confirmation_digest=digest(value))


def commit_bundle(book, cmd, p, preview, actor):
    if cmd != "valuation-run":
        out = []
        for kind, oid, data in preview["input_manifest"]["changes"]:
            if kind == "feedback" and out:
                data = dict(data, result_thesis_ref=out[0])
            out.append(book.add(kind, dict(data, actor=actor), oid))
        return dict(ref=out[-1], versions=out)
    result = preview["computed_result"]
    if result.get("blocked"):
        raise ValueError(result["blocked"])
    refs = {}
    for k, candidate in preview["candidate_snapshots"].items():
        h = candidate["content_hash"]
        obj = book.get(k, h, False)
        refs[k] = obj["ref"] if obj else book.add(k, candidate["content"], h)
    data = dict(
        preview["input_manifest"],
        manifest=preview["input_manifest"],
        request={k: v for k, v in p.items() if k != "assumptions"},
        snapshots=refs,
        result=result,
        actor=actor,
        input_hash=digest([preview["input_manifest"], refs]),
        result_hash=digest(result),
        computation_status="computed",
    )
    ref = book.add("run", data)
    approval = book.add(
        "approval", dict(run=ref, actor=actor, note=p["review_note"], outcome="reviewed"), ref["object_id"]
    )
    return dict(ref=ref, approval=approval, snapshots=refs)


def command(conn, cmd, p, *, confirm=None, key=None, clock=None, principal=LOCAL, raw=None, ledger=None):
    """Caller supplies no trusted actor, computed rows or database time in p."""
    clock = clock or SystemClock()
    ledger = ledger if ledger is not None else conn
    if not isinstance(p, dict) or set(p) & {
        "actor",
        "principal",
        "recorded_at",
        "computed_result",
        "expected_heads",
    }:
        raise AppError("invalid_input", "invalid command fields")
    capability = "draft" if cmd == "evidence-import" else "confirm"
    try:
        principal.authorize(capability, p.get("account"))
        if len(encode(p).encode()) > 2 << 20 or raw is not None and len(raw) > 32 << 20:
            raise ValueError("input size limit exceeded")
        p = canonical(p)
        if type(p.get("historical", False)) is not bool:
            raise ValueError("historical requires a boolean")
        if p.get("analysis_mode", "recorded_state") != "recorded_state":
            raise ValueError("unsupported analysis mode")
        if cmd in ("holding-review", "valuation-run") and not p.get("as_of"):
            raise ValueError("explicit as_of required")
        scope = digest(
            [principal.profile, principal.actor, library(conn), library(ledger), p.get("account")]
        )
        if confirm is not None and (not isinstance(key, str) or not key.strip() or len(key) > 160):
            raise ValueError("idempotency key required")
        request_hash = digest([p, digest(raw) if raw is not None else None, confirm])
        if cmd == "evidence-import" and confirm is not None:
            if not raw:
                raise ValueError("missing original")
            from ...research_store import archive_original

            archive_original(archive(conn), raw, "")
        with (
            write_unit(conn) if confirm is not None else snapshot(conn),
            snapshot(ledger),
            localcontext() as ctx,
        ):
            ctx.prec = 64
            if confirm is not None:
                prior = conn.execute(
                    "SELECT request_hash,result FROM research_receipts WHERE scope=? AND command=? AND key=?",
                    (scope, cmd, key),
                ).fetchone()
                if prior:
                    if prior[0] != request_hash:
                        raise AppError("idempotency_conflict", "idempotency_conflict", http_status=409)
                    return json.loads(prior[1])
            now = clock.now()
            at = cutoff(p.get("as_of"), now)
            book = Book(conn, at)
            try:
                preview = bundle(book, cmd, p, scope, raw, ledger)
            except ValueError as e:
                if confirm is not None:
                    raise ValueError("version_conflict") from e
                raise
            if confirm is None:
                return preview
            if preview["confirmation_digest"] != confirm:
                raise ValueError("version_conflict")
            current = Book(conn, now)
            if at < current.at and p.get("as_of") and not p.get("historical"):
                # Historical links (e.g. supersedes) are not live head requirements.
                if conn.execute(
                    "SELECT 1 FROM research_versions WHERE recorded_at>? AND kind IN "
                    "('company','security_mapping','thesis','facts','market','verification','model','metric_definition','feedback','item','calendar_session') LIMIT 1",
                    (at,),
                ).fetchone():
                    raise ValueError("version_conflict: select historical or refresh cutoff")
            if p.get("as_of") and cmd not in ("valuation-run", "holding-review"):
                raise ValueError("historical edits prohibited")
            saved = commit_bundle(current, cmd, p, preview, principal.actor)
            saved.update(confirmation_digest=confirm, recorded_at=current.at)
            aid = audit.record(
                conn,
                actor=Actor(principal.actor),
                action="research." + cmd,
                subject_type=saved["ref"]["object_type"],
                subject_id=saved["ref"]["object_id"],
                occurred_at=current.at,
                detail=dict(receipt_hash=digest(saved), request_hash=request_hash),
            )
            conn.execute(
                "INSERT INTO research_receipts VALUES(?,?,?,?,?,?)",
                (scope, cmd, key, request_hash, encode(saved), aid),
            )
            return saved
    except PermissionError as exc:
        raise AppError("forbidden", "not authorized", http_status=403) from exc
    except (ValueError, KeyError, TypeError, IndexError, ArithmeticError, AttributeError) as exc:
        reason = str(exc)
        code = next(
            (
                k
                for k in (
                    "version_conflict",
                    "unsupported_model",
                    "unsupported_basis",
                    "cutoff_violation",
                    "evidence_unverified",
                )
                if k in reason
            ),
            "invalid_input",
        )
        raise AppError(code, reason, http_status=409 if code == "version_conflict" else 400) from exc
