"""Signed, aggregate-only household snapshot. Query-only, no initialization."""

from __future__ import annotations

import base64
import json
import os
import re
import stat
import tempfile
from contextlib import closing
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

from .app.uow import connect_readonly

CONTRACT = "household-investment-snapshot/v1"
FIELDS = ("cash", "stock_market_value", "debt", "net_asset")


def cents(value):
    n = Decimal(str(value)) * 100
    if not n.is_finite() or n != n.to_integral_value() or abs(n) > 10**15:
        raise ValueError("invalid minor-unit amount")
    return int(n)


def snapshot(conn, account, alias, day, revision):
    date.fromisoformat(day)
    if revision < 1 or not re.fullmatch(r"[a-zA-Z][A-Za-z0-9_-]{0,63}", alias):
        raise ValueError("invalid household alias or revision")
    a = conn.execute(
        "SELECT account_ref,base_currency FROM accounts WHERE account_id=?", (account,)
    ).fetchone()
    if not a or not a["account_ref"]:
        raise ValueError("unregistered source account")
    row = conn.execute(
        """SELECT s.*,b.imported_at,b.status,b.source_kind,b.account_id AS batch_account FROM account_snapshots s
        LEFT JOIN import_batches b ON b.batch_id=s.source_batch_id WHERE s.account_id=? AND as_of_date<=?
        ORDER BY as_of_date DESC LIMIT 1""",
        (account, day),
    ).fetchone()
    reason = []
    currency = a["base_currency"]
    valuation = None
    now = datetime.now(timezone.utc)
    known = now.isoformat()
    amounts = [None] * 4
    if not row:
        reason.append("snapshot_missing")
    else:
        if row["as_of_date"] != day:
            reason.append("stale_valuation")
        if (
            row["verification_status"] != "verified"
            or row["source_kind"] != "holdings"
            or row["status"] != "success"
            or row["batch_account"] != account
        ):
            reason.append("unverified_holdings")
        evidence = conn.execute(
            """SELECT detail_json FROM audit_log WHERE action='holdings_valuation' AND subject_type='import_batch' AND subject_id=? ORDER BY seq DESC LIMIT 1""",
            (row["source_batch_id"],),
        ).fetchone()
        metadata = json.loads(evidence[0]) if evidence else {}
        currency = metadata.get("currency") or "UNKNOWN"
        valuation = metadata.get("valuation_at")
        if currency != "CNY" or currency != a["base_currency"]:
            reason.append("currency_unverified_or_unsupported")
        try:
            k = datetime.fromisoformat(row["imported_at"])
            if k.tzinfo is None or k > now:
                raise ValueError
            known = k.isoformat()
            stamp = datetime.fromisoformat(valuation)
            if (
                stamp.tzinfo is None
                or stamp > k
                or stamp.astimezone(ZoneInfo("Asia/Shanghai")).date().isoformat() != day
            ):
                raise ValueError
        except (ValueError, TypeError):
            reason.append("valuation_time_unverified")
            valuation = None
        try:
            amounts = [cents(row[k]) for k in FIELDS]
            cash, mv, debt, nav = amounts
            positions = conn.execute(
                "SELECT market_value,verification_status,source_batch_id,financed_debt FROM account_snapshot_positions WHERE account_id=? AND as_of_date=?",
                (account, row["as_of_date"]),
            ).fetchall()
            disclosed_debts = [
                cents(p["financed_debt"])
                for p in positions
                if p["financed_debt"] is not None
            ]
            if (
                any(amount < 0 for amount in disclosed_debts)
                or sum(disclosed_debts) > debt
                or min(cash, mv, debt) < 0
                or cash + mv - debt != nav
                or any(
                    p[1] != "verified" or p[2] != row["source_batch_id"]
                    for p in positions
                )
                or sum(cents(p[0]) for p in positions) != mv
            ):
                raise ValueError
        except (ValueError, InvalidOperation, TypeError):
            reason.append("components_do_not_reconcile")
    if reason:
        amounts = [None] * 4
    payload = dict(
        schema_version=1,
        source="investment-system.local",
        account_ref=alias,
        as_of=day,
        known_at=known,
        revision=revision,
        currency=currency,
        mode="unavailable" if reason else "components",
        quality="unavailable" if reason else "complete",
        reason_codes=reason,
    )
    payload.update(
        zip(
            (
                "cash_minor",
                "securities_market_value_minor",
                "debt_minor",
                "net_asset_minor",
            ),
            amounts,
            strict=True,
        )
    )
    return {
        "contract": CONTRACT,
        "origin_ref": a["account_ref"],
        "valuation_at": valuation,
        "snapshot": payload,
    }


def signing_key(path):
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    except ModuleNotFoundError as exc:
        if exc.name != "cryptography":
            raise
        raise ValueError("Signed export requires the investment-ledger[wealth] extra") from None

    secret = Path(path)
    if (
        secret.is_symlink()
        or not stat.S_ISREG(secret.stat().st_mode)
        or secret.stat().st_uid != os.getuid()
        or secret.stat().st_mode & 0o077
    ):
        raise ValueError("signing key must be a private owner-only regular file")
    key = serialization.load_pem_private_key(secret.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("expected Ed25519 private key")
    return key


def export(args):
    key = signing_key(args.signing_key)
    with closing(connect_readonly(args.db)) as conn:
        conn.execute("BEGIN")
        body = snapshot(conn, args.account, args.alias, args.as_of, args.revision)
    msg = json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    obj = {**body, "signature": base64.b64encode(key.sign(msg)).decode()}
    out = Path(args.out).absolute()
    parent = out.parent.resolve()
    if (
        parent.stat().st_uid != os.getuid()
        or parent.stat().st_mode & 0o077
        or any((p / ".git").exists() for p in (parent, *parent.parents))
    ):
        raise ValueError("export to a private directory outside Git")
    with tempfile.NamedTemporaryFile(
        mode="w", dir=parent, prefix=".wealth-export-", delete=False
    ) as f:
        temp = Path(f.name)
        try:
            json.dump(obj, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
            os.link(temp, out)
        finally:
            temp.unlink(missing_ok=True)
    print("household snapshot exported:", body["snapshot"]["quality"])
