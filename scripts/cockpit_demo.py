"""Reproducible, synthetic-only R1 walkthrough using the public CLI in process."""

import argparse
import io
import json
from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

from investment_ledger.cli import main
from investment_ledger.db import connect, initialize
from investment_ledger.financial_facts import BRIDGE
from investment_ledger.research_store import digest


def now():
    return datetime.now(timezone.utc).isoformat()


def cli(*args):
    output = io.StringIO()
    with redirect_stdout(output):
        try:
            status = main(["research", *map(str, args)])
        except SystemExit as exc:
            raise ValueError((args[0], output.getvalue())) from exc
    if status:
        raise ValueError(output.getvalue())
    return json.loads(output.getvalue())


def run(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    db = root / "research.sqlite3"
    ledger = root / "account.sqlite3"
    with closing(connect(db)) as c:
        initialize(c)
    with closing(connect(ledger)) as c, c:
        initialize(c)
        c.executescript("""
        INSERT INTO accounts(account_id,broker,created_at) VALUES
         ('fixture','synthetic','2024-01-01T00:00:00Z'),('empty','synthetic','2024-01-01T00:00:00Z');
        INSERT INTO import_batches(batch_id,account_id,broker,source_path,file_sha256,imported_at,status,source_kind)
         VALUES('demo','fixture','synthetic','test','fixture','2025-01-03T10:00:00Z','success','holdings');
        INSERT INTO account_snapshots(account_id,as_of_date,source_batch_id) VALUES('fixture','2025-01-03','demo');
        """)
        for code, ex in [("000001", "SZ"), ("00001.HK", "HK"), ("999999", "SH")]:
            c.execute("INSERT INTO instruments(symbol,exchange,name) VALUES(?,?,?)", (code, ex, "fixture"))
            c.execute(
                """INSERT INTO account_snapshot_positions(account_id,as_of_date,symbol,source_batch_id,name,quantity,verification_status)
              VALUES('fixture','2025-01-03',?,'demo','fixture','20','unverified')""",
                (code,),
            )
    serial = 0

    def file(name, p):
        path = root / (name + ".json")
        path.write_text(json.dumps(p, ensure_ascii=False, indent=2))
        return path

    def read(name, *args):
        return cli(name, "--db", db, *args)

    def submit(cmd, p, *args):
        nonlocal serial
        serial += 1
        path = file(f"{serial:02}-{cmd}", p)
        params = ("--input", path, *args)
        preview = read(cmd, *params)
        result = read(cmd, *params, "--confirm", preview["confirmation_digest"], "--key", serial)
        return result["ref"]

    def approve(ref):
        submit(
            "verify",
            dict(
                kind=ref["object_type"],
                id=ref["object_id"],
                version=ref["version"],
                outcome="verified",
                reason="synthetic review",
            ),
        )
        return ref["object_id"]

    def source(label, doc=None):
        raw = root / (label + ".txt")
        raw.write_bytes(b"%PDF-1.4\nSYNTHETIC " + label.encode() + b"\n%%EOF")
        p = dict(
            source="synthetic",
            locator="table 1",
            published_on="2025-01-02",
            known_at="2025-01-03T10:00:00Z",
        )
        if doc:
            card = dict(
                kind="issuer_baseline",
                symbol="000001.SZ",
                locator="p1",
                source_url="https://static.cninfo.com.cn/finalpage/2025-01-02/000000.PDF",
                raw_sha256=digest(raw.read_bytes()),
                period_end="2024-12-31",
                current=doc,
                prior=doc,
                currency="CNY",
                basis="fixture",
                limits="synthetic",
            )
            read("filing", "--card", file("baseline", card), "--original", raw, "--reviewed")
            p["document_id"] = read("filing-list")[0]["document_id"]
        return approve(submit("evidence-import", p, "--original", raw))

    for pool in ("growth", "cash"):
        members = [
            dict(exchange=ex, code="1", group="core", stage="research", name="Synthetic", rank=j + 1)
            for j, ex in enumerate(("SZSE", "HKEX"))
        ]
        path = file(pool, dict(pool=pool, source="synthetic", version=1, members=members))
        r = read("pool-import", "--input", path)
        read("pool-import", "--input", path, "--confirm", r["receipt"])
    cards = read("opportunity-list", "--unique")["cards"]
    cid = cards[0]["company_id"]
    ev = source("market")
    changes = []
    for card in cards:
        s = read("company-profile", "--security", card["security_id"])["security"]
        changes.append(
            dict(
                mapping_id=s["mapping_ref"]["object_id"],
                exchange=s["exchange"],
                code=s["code"],
                security_id=s["security_id"],
                status="verified",
                valid_from="2024-01-01T00:00:00Z",
                share_class="A" if s["exchange"] == "SZSE" else "H",
                economic_rights="equal_ordinary",
            )
        )
    submit(
        "identity-review",
        dict(
            company_id=cid,
            name="Fixture issuer",
            business="synthetic",
            industry="ordinary_nonfinancial",
            evidence_id=ev,
            reason="synthetic cross listing",
            mappings=changes,
        ),
    )
    income = source("baseline", dict(revenue="200", cost="120", operating_cash="100", capex="50"))
    basic = dict(
        company_id=cid,
        scope="consolidated",
        period_start="2024-01-01",
        period_end="2024-12-31",
        period_type="annual",
        multiplier="1",
        currency="CNY",
        accounting_standard="synthetic-v1",
        revision_basis="initial",
        policy="operating",
        locator="p1",
    )
    approve(submit("facts-import", dict(basic, evidence_id=income)))
    extra = dict(
        ordinary_profit="200",
        weighted_basic_shares="200",
        debt_cash_proceeds="20",
        debt_principal_cash_repaid="0",
        adjustments="0",
        **dict.fromkeys(BRIDGE, "0"),
    )
    facts_id = approve(submit("facts-import", dict(basic, evidence_id=ev, values=extra)))
    # Synthetic calendar, deliberately independent of real trading hours/holidays.
    end = datetime.now(timezone.utc)
    last = end.replace(hour=8, minute=0, second=0, microsecond=0)
    while last > end or last.weekday() > 4:
        last -= timedelta(days=1)
    at = last.isoformat()
    for m in changes:
        hk = m["share_class"] == "H"
        market = dict(
            evidence_id=ev,
            security_id=m["security_id"],
            quote_at=at if hk else (last - timedelta(hours=1)).isoformat(),
            known_at=now(),
            coverage_until=at,
            price="11" if hk else "20",
            currency="HKD" if hk else "CNY",
            quote_type="close",
            adjustment_basis="unadjusted",
            session="full",
            action_coverage="reconciled",
            suspended=False,
            rights_checked=True,
            dilution="no_potential_dilution",
            calendar_version="synthetic-1",
            calendar_locator="p1",
            action_locator="p2",
            share_locator="p3",
            price_locator="p4",
            class_shares={c["security_id"]: "100" for c in cards},
        )
        if hk:
            market["fx"] = dict(base="CNY", quote="HKD", rate="1.1", rate_at=at, known_at=at, locator="p5")
        approve(submit("market-import", market))

    def value(m, thesis=None):
        p = dict(
            analysis_level="L1",
            security_id=m["security_id"],
            valuation_at=at,
            period_type="annual",
            period_end="2024-12-31",
            review_note="synthetic review",
        )
        if thesis:
            bridge = [
                dict(
                    claim_or_asset_id=k,
                    value_basis="book_proxy",
                    amount="0",
                    currency="CNY",
                    measurement_date=last.date().isoformat(),
                    scope="consolidated",
                    included_in_fcff=False,
                    approved=True,
                    sensitivity="synthetic proxy",
                    rationale="fixture",
                    direction="add" if k == "non_operating_assets" else "subtract",
                )
                for k in BRIDGE
            ]
            a = dict(
                forecast_basis="rolling_12_months_from_valuation_at",
                cashflow_type="FCFF",
                tax_basis="after_operating_tax",
                model_currency="CNY",
                price_basis="nominal",
                discount_basis=dict(
                    currency="CNY",
                    price_basis="nominal",
                    wacc_tax_basis="after_tax",
                    rate_convention="effective_annual",
                ),
                bridge=bridge,
                terminal_normalized=True,
                ordinary_equity_positive=True,
                formed_at=now(),
                rationale="fixture",
                historical_difference="synthetic assumptions",
                invalidation="volume",
                capital_structure="fixture",
                risk="fixture",
                selection_reason="driver",
                lease_policy="none",
                operating_drivers="fixture",
                cases={
                    k: dict(fcff=[n] * 3, wacc="0.1", g="0", rationale="synthetic")
                    for k, n in [("bear", "100"), ("base", "200"), ("bull", "300")]
                },
            )
            p.update(analysis_level="L2", primary_thesis_ref=thesis, assumptions=a)
        return submit("valuation-run", dict(p, as_of=now()))

    for m in changes:
        value(m)

    def view(eid, status):
        return dict(
            company_id=cid,
            status=status,
            headline="Synthetic growth",
            horizon_months=36,
            formed_at=now(),
            review_due="2099-01-01",
            scope="consolidated",
            risks="competition",
            drivers="volume",
            reason="manual fixture",
            hypotheses=[
                dict(key="volume", claim="volume grows", falsifier="volume falls", materiality="high")
            ],
            sources=[
                dict(id=eid, key="volume", stance="challenge" if status == "challenged" else "support")
            ],
        )

    primary = submit("thesis-import", view(income, "supported"))
    for m in changes:
        value(m, primary)
    before = now()
    args = (
        "holding-review",
        "--db",
        ledger,
        "--research-db",
        db,
        "--account",
        "fixture",
        "--as-of",
        before,
    )
    preview = cli(*args)
    review = cli(*args, "--confirm", preview["confirmation_digest"], "--key", "review")["ref"]["object_id"]
    read("context-export", "--review", review, "--output", root / "context.json")
    new = source("counterexample")
    item = submit(
        "review-open",
        dict(thesis_id=primary["object_id"], evidence_id=new, locator="p1", reason="volume fell"),
    )
    revision = dict(view(new, "challenged"), thesis_id=primary["object_id"], base_version=1)
    submit(
        "feedback",
        dict(
            item_id=item["object_id"],
            item_version=1,
            note="volume fell",
            outcome="confirmed_challenge",
            revision=revision,
        ),
    )
    return dict(
        before=before,
        company=cid,
        review=review,
        facts_id=facts_id,
        primary=primary,
        security=changes[0]["security_id"],
        as_of=now(),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    config = parser.parse_args()
    summary = run(config.out)
    (config.out / "summary.json").write_text(json.dumps(summary))
    print("SYNTHETIC", json.dumps(summary))
