import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from investment_ledger.app import audit
from investment_ledger.app.commands.cockpit import command
from investment_ledger.app.errors import AppError
from investment_ledger.app.ports import FixedClock
from investment_ledger.app.queries.cockpit import (
    company,
    opportunities,
    portfolio,
    valuation_rows,
)
from investment_ledger.boundaries import Principal
from investment_ledger.db import account_reference, connect
from investment_ledger.financial_facts import financial_snapshot
from investment_ledger.research_recovery import bundle, restore, validate
from investment_ledger.research_store import Book, archive, stamp
from scripts.backup_db import backup
from scripts.cockpit_demo import cli, now, run
from tests.test_app import AppFixture
from tests.test_web import WEB_DEPS_AVAILABLE


def received(hour):
    return FixedClock(datetime(2025, 1, 3, hour, tzinfo=timezone.utc))


class Atomic(AppFixture):
    def setUp(self):
        super().setUp()
        self.p = dict(
            source="fixture", locator="p1", published_on="2025-01-02", known_at="2025-01-03T09:00:00Z"
        )
        self.args = dict(raw=b"original", clock=received(10))

    def issue(self, cmd, p, key, **kwargs):
        receipt = command(self.conn, cmd, p, **kwargs)
        return command(self.conn, cmd, p, confirm=receipt["confirmation_digest"], key=key, **kwargs)

    def test_append_verification_and_revocation_by_cutoff(self):
        r = self.issue("evidence-import", self.p, "doc", **self.args)["ref"]
        d = dict(id=r["object_id"], kind="evidence", version=1, reason="fixture", outcome="verified")
        self.issue("verify", d, "approval", clock=received(14))
        self.issue("verify", dict(d, outcome="revoked"), "withdraw", clock=received(15))
        for h, wanted in [(12, "unverified"), (14, "verified"), (16, "revoked")]:
            b = Book(self.conn, received(h).now())
            self.assertEqual(wanted, b.decision(r)[0])
            self.assertEqual(b.exact(r)["ref"], r)
        self.assertFalse(Book(self.conn, received(9).now()).rows("evidence"))
        with self.assertRaises(AppError):
            command(
                self.conn, "evidence-import", dict(self.p, known_at="2025-01-02T15:59:59Z"), **self.args
            )

    def test_agent_cannot_review_or_impersonate(self):
        with self.assertRaises(AppError):
            command(self.conn, "verify", {}, principal=Principal("local_private", "agent"))
        with self.assertRaises(AppError):
            command(
                self.conn,
                "evidence-import",
                self.p,
                principal=Principal("remote_restricted", "local"),
                **self.args,
            )
        with self.assertRaises(AppError):
            command(self.conn, "evidence-import", dict(self.p, actor="local"), **self.args)

    def test_parallel_retry_single_audit_and_payload_conflict(self):
        db = self.db_path
        start = Barrier(2)
        before = self.conn.total_changes
        preview = command(self.conn, "evidence-import", self.p, **self.args)
        self.assertEqual(before, self.conn.total_changes)
        self.assertFalse(archive(self.conn).exists())
        params = dict(self.args, confirm=preview["confirmation_digest"], key="retry")

        def worker(_):
            with closing(connect(db)) as c:
                start.wait(timeout=5)
                return command(c, "evidence-import", self.p, **params)

        with ThreadPoolExecutor(2) as executor:
            first, second = executor.map(worker, range(2))
        self.assertEqual(first, second)
        self.assertEqual(1, audit.verify(self.conn).entries)
        with self.assertRaisesRegex(AppError, "idempotency_conflict"):
            command(self.conn, "evidence-import", dict(self.p, locator="p2"), **params)
        with self.assertRaisesRegex(AppError, "version_conflict"):
            command(self.conn, "evidence-import", self.p, **dict(params, key="new"))

    def test_legacy_account_and_unverified_marks(self):
        self.seed_verified_snapshot()
        b = Book(self.conn, "2026-01-02T15:59:59.999999Z")
        x = portfolio(b, self.conn, "a1", {})
        self.assertEqual(x["nav"], "10500")
        self.assertEqual(x["positions"][0]["quantity"], "50")
        self.assertIsNotNone(x["positions"][0]["weight"])
        with self.conn:
            self.conn.execute("update accounts set base_currency='HKD'")
        y = portfolio(b, self.conn, "a1", {})
        self.assertIsNone(y["nav"])
        self.assertIsNone(y["positions"][0]["weight"])
        self.assertEqual(y["risk_status"], "unknown")


class Workflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.cockpit_clock import after_close

        after_close(cls)
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name) / "demo"
        cls.summary = run(cls.root)
        cls.db = cls.root / "research.sqlite3"
        cls.account = cls.root / "account.sqlite3"
        cls.original = cls.root / "bundle"
        bundle(cls.db, cls.original, backup)

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.work = Path(scratch.name)
        self.path = self.work / "restored.db"
        restore(self.original, self.path, backup)
        self.c = connect(self.path)
        self.addCleanup(self.c.close)
        self.book = Book(self.c, now())
        self.before = Book(self.c, self.summary["before"])

    def fixture(self, name):
        return json.loads((self.root / (name + ".json")).read_text())

    def test_cross_pool_and_two_levels(self):
        cards = opportunities(self.before)["cards"]
        self.assertEqual(len(cards), 4)
        self.assertEqual(len({c["security_id"] for c in cards}), 2)
        self.assertEqual(len({c["company_id"] for c in cards}), 1)
        rows = valuation_rows(self.before)
        self.assertEqual(len(rows), 4)
        for r in rows:
            self.assertTrue(r["usable"])
            d = r["data"]
            self.assertEqual("70", d["result"]["metrics"]["fcfe"])
            self.assertEqual("15", d["result"]["metrics"]["issuer_blended_pe"])
            self.assertEqual(
                "20" if d["identity"]["exchange"] == "SZSE" else "10",
                d["result"]["metrics"]["security_pe_basic"],
            )
            if d["analysis_level"] == "L1":
                self.assertNotIn("primary_thesis_ref", d)
                self.assertNotIn("assumptions", d["snapshots"])
        self.assertEqual(1, len(self.book.rows("financial")))
        self.assertEqual(
            [False, False, True, True], [r["valuation_review_required"] for r in valuation_rows(self.book)]
        )
        self.assertEqual(
            "supported", company(self.before, self.summary["security"])["theses"][0]["data"]["status"]
        )
        self.assertEqual(
            "challenged", company(self.book, self.summary["security"])["theses"][0]["data"]["status"]
        )
        self.assertTrue(
            all("thesis_review_required" in r["limitations"] for r in opportunities(self.book)["cards"])
        )
        self.assertFalse(self.c.execute("select count(*) from instruments").fetchone()[0])

    def test_frozen_context_and_incomplete_account(self):
        before = self.fixture("context")
        review = before["review"]["data"]
        self.assertEqual(len(review["positions"]), 3)
        self.assertEqual(review["coverage"]["valuation_covered"], 2)
        self.assertIn("identity_unverified", review["positions"][2]["limitations"])
        self.assertIsNone(review["nav"])
        self.assertTrue(all(r["weight"] is None for r in review["positions"]))
        out = self.work / "new.json"
        cli("context-export", "--db", self.path, "--review", self.summary["review"], "--output", out)
        after = json.loads(out.read_text())
        for x in (before, after):
            del x["generated_at"]
        self.assertEqual(before, after)
        self.assertEqual(0, out.stat().st_mode & 0o077)
        with closing(connect(self.account)) as db:
            self.assertEqual(0, db.execute("SELECT count(*) FROM decision_snapshots").fetchone()[0])
            self.assertEqual(0, db.execute("SELECT count(*) FROM trades").fetchone()[0])
            self.assertEqual(0, db.execute("SELECT count(*) FROM research_receipts").fetchone()[0])

    def test_atomic_run_and_no_client_results(self):
        p = dict(self.fixture("17-valuation-run"), historical=True)
        before = self.c.total_changes
        v = command(self.c, "valuation-run", p)
        self.assertEqual(before, self.c.total_changes)
        self.assertTrue(all("object_id" not in s for s in v["candidate_snapshots"].values()))

        def counts():
            return [
                self.c.execute("SELECT count(*) FROM " + t).fetchone()[0]
                for t in ("research_versions", "research_links", "research_receipts", "audit_log")
            ]

        initial = counts()
        with patch.object(audit, "record", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                command(self.c, "valuation-run", p, confirm=v["confirmation_digest"], key="roll")
        self.assertEqual(initial, counts())
        v["computed_result"]["cases"]["base"]["margin"] = "999"
        params = dict(confirm=v["confirmation_digest"], key="roll")
        receipt = command(self.c, "valuation-run", p, **params)
        self.assertEqual(receipt, command(self.c, "valuation-run", p, **params))
        self.assertFalse(self.before.get("run", receipt["ref"]["object_id"], False))
        stored = Book(self.c, now()).exact(receipt["ref"])["data"]
        self.assertNotEqual("999", stored["result"]["cases"]["base"]["margin"])
        self.assertEqual(5, validate(self.c)["runs"])

    def test_bad_assumptions_and_market(self):
        for k, val in [("currency", "HKD"), ("price_basis", "real"), ("wacc_tax_basis", "pre_tax")]:
            p = self.fixture("17-valuation-run")
            p["assumptions"]["discount_basis"][k] = val
            with self.assertRaisesRegex(AppError, "unsupported_basis"):
                command(self.c, "valuation-run", p)
        p = self.fixture("17-valuation-run")
        p["assumptions"]["cases"]["base"]["currency"] = "HKD"
        with self.assertRaisesRegex(AppError, "unsupported_basis"):
            command(self.c, "valuation-run", p)
        p = self.fixture("10-market-import")
        for update in [
            dict(
                quote_at="2025-01-04T07:00:00Z",
                known_at="2025-01-05T00:00:00Z",
                coverage_until="2025-01-04T08:00:00Z",
            ),
            dict(session="open"),
            dict(suspended=True),
            dict(calendar_locator=""),
            dict(dilution="unknown"),
        ]:
            with self.assertRaises(AppError):
                command(self.c, "market-import", dict(p, **update))

    def test_revoked_fact_does_not_resurrect(self):
        p = dict(self.fixture("08-facts-import"), facts_id=self.summary["facts_id"])
        p["values"]["ordinary_profit"] = "0"

        def save(n, p):
            v = command(self.c, n, p)
            return command(self.c, n, p, confirm=v["confirmation_digest"], key="revision")

        r = save("facts-import", p)["ref"]
        save(
            "verify", dict(id=r["object_id"], kind="facts", version=2, outcome="revoked", reason="fixture")
        )
        self.assertNotIn(
            "ordinary_profit",
            financial_snapshot(Book(self.c, now()), p["company_id"], "2024-12-31", "annual")["values"],
        )
        self.assertEqual(
            "200",
            financial_snapshot(self.before, p["company_id"], "2024-12-31", "annual")["values"][
                "ordinary_profit"
            ],
        )
        self.assertTrue(all(r["valuation_review_required"] for r in valuation_rows(Book(self.c, now()))))

    def test_tampered_or_missing_original_and_restore(self):
        self.assertEqual([self.fixture("context")["context_hash"]], validate(self.c)["contexts"])
        path = next(archive(self.c).iterdir())
        path.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "original"):
            validate(self.c)
        with self.assertRaises(ValueError):
            restore(self.original, self.path, backup)
        target = self.work / "only.db"
        backup(self.db, target)
        with closing(connect(target)) as only:
            with self.assertRaisesRegex(ValueError, "original"):
                validate(only)

    @unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra")
    def test_pages_and_history(self):
        from fastapi.testclient import TestClient

        from investment_ledger.web.app import create_app

        app = create_app(
            db_path=self.account, research_db=self.path, bootstrap_token="synthetic", read_only=True
        )
        with TestClient(app, base_url="http://127.0.0.1:8787") as client:
            client.post("/api/v1/session", json={"token": "synthetic"}).raise_for_status()
            profile = "/research/companies/" + self.summary["security"]
            for path, label in [
                ("/", "监控覆盖不足"),
                ("/research/pools", "Synthetic"),
                ("/research/opportunities", "集团混合 PE"),
                (profile, "confirmed_challenge"),
                ("/research/reviews", "volume fell"),
                ("/portfolio/" + account_reference("fixture"), "999999"),
            ]:
                response = client.get(path)
                self.assertEqual(response.status_code, 200, path)
                self.assertIn(label, response.text)
            old = client.get(profile, params={"as_of": self.summary["before"]})
            self.assertNotIn("confirmed_challenge", old.text)
            self.assertIn("supported", old.text)
            self.assertIn(">0</td>", old.text)
            self.assertNotIn("999999", client.get("/", params={"account": account_reference("empty")}).text)
            self.assertEqual(
                client.get("/api/v1/research/valuations").json(), cli("valuation-list", "--db", self.path)
            )

    def store(self, cmd, p, key="new"):
        v = command(self.c, cmd, p)
        return command(self.c, cmd, p, confirm=v["confirmation_digest"], key=key)

    def test_explicit_correction_rebase_and_new_valuation(self):
        item = self.fixture("22-feedback")
        with self.assertRaisesRegex(AppError, "rebase"):
            command(self.c, "feedback", item)
        base = self.book.get("thesis", item["revision"]["thesis_id"])["ref"]
        prev = self.book.get("feedback", item["item_id"])["ref"]
        change = dict(
            item["revision"],
            base_version=2,
            status="supported",
            formed_at=now(),
            sources=[dict(item["revision"]["sources"][0], stance="support")],
        )
        correction = dict(
            item,
            revision=change,
            previous_decision=prev,
            rebase_ref=base,
            rebase_reason="checked current evidence",
            outcome="correction",
            note="independent reassessment",
        )
        rollback = self.correction_counts()
        with patch.object(audit, "record", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.store("feedback", correction)
        self.assertEqual(rollback, self.correction_counts())
        revised = self.store("feedback", correction)["versions"][0]
        self.assertEqual(3, revised["version"])
        p = self.fixture("17-valuation-run")
        p["assumptions"]["formed_at"] = now()
        result = self.store("valuation-run", dict(p, as_of=now(), primary_thesis_ref=revised))
        current = valuation_rows(Book(self.c, now()))
        self.assertEqual(result["ref"], current[-1]["ref"])
        self.assertTrue(current[-1]["usable"])
        self.assertFalse(current[2]["usable"])
        self.assertEqual(5, validate(self.c)["runs"])

    def correction_counts(self):
        return tuple(
            self.c.execute("select count(*) from " + t).fetchone()[0]
            for t in ("research_versions", "research_receipts", "research_links", "audit_log")
        )

    def test_parallel_thesis_cannot_hide_challenge_in_other_pool(self):
        thesis = self.fixture("16-thesis-import")
        other = self.store("thesis-import", dict(thesis, formed_at=now()))["ref"]
        p = self.fixture("17-valuation-run")
        p["assumptions"]["formed_at"] = now()
        self.store("valuation-run", dict(p, primary_thesis_ref=other, as_of=now()))
        b = Book(self.c, now())
        for pool in ("cash", "growth"):
            row = next(x for x in opportunities(b, pool)["cards"] if x["security_id"] == p["security_id"])
            self.assertEqual(2, len(row["theses"]))
            self.assertTrue(row["runs"][-1]["valuation_review_required"])
            self.assertEqual(1, len(row["runs"][-1]["data"]["conflicts"]))

    def test_same_interval_and_code_reuse(self):
        from investment_ledger.company_registry import mappings

        p = self.fixture("03-identity-review")
        initial = p["mappings"][0]
        self.store("identity-review", dict(p, mappings=[initial]))
        second = dict(initial, valid_from="2025-01-02T00:00:00Z")
        del second["mapping_id"], second["security_id"]
        with self.assertRaisesRegex(AppError, "overlapping"):
            command(self.c, "identity-review", dict(p, mappings=[second]))
        self.store(
            "identity-review",
            dict(p, mappings=[dict(initial, valid_to=second["valid_from"]), second]),
            "reuse",
        )

        def active(at):
            return next(
                x for x in mappings(Book(self.c, now()), at) if x["exchange"] == initial["exchange"]
            )

        self.assertEqual(initial["security_id"], active("2025-01-01T23:59:59Z")["security_id"])
        current = active(second["valid_from"])
        self.assertNotEqual(current["security_id"], initial["security_id"])
        revoke = dict(
            second,
            security_id=current["security_id"],
            mapping_id=current["mapping_ref"]["object_id"],
            status="revoked",
        )
        self.store("identity-review", dict(p, mappings=[revoke]), "revoke")
        with self.assertRaises(StopIteration):
            active(second["valid_from"])
        self.assertEqual(2, len(list(mappings(self.before, self.before.at))))

    def test_unverified_conflict_is_local_and_quarter_contract(self):
        p = self.fixture("08-facts-import")
        for change in [
            dict(period_type="quarter"),
            dict(scope="segment"),
            dict(multiplier="0"),
            dict(period_type="ttm", ttm_basis="four_comparable_quarters"),
            dict(values={"ordinary_profit": True}),
        ]:
            with self.assertRaises(AppError):
                command(self.c, "facts-import", dict(p, **change))
        r = self.store("facts-import", dict(p, values=dict(ordinary_profit="1")))["ref"]
        self.store(
            "verify",
            dict(
                kind="facts", id=r["object_id"], version=r["version"], reason="fixture", outcome="verified"
            ),
        )
        b = Book(self.c, now())
        f = financial_snapshot(b, p["company_id"], p["period_end"], "annual")
        self.assertEqual("conflict", f["limitations"]["ordinary_profit"])
        self.assertNotIn("ordinary_profit", f["values"])
        self.assertEqual("200", f["values"]["revenue"])

    def test_snapshot_head_changes_between_preview_and_confirmation(self):
        ledger = self.work / "ledger.db"
        backup(self.account, ledger)
        with closing(connect(ledger)) as c:
            p = dict(account="fixture", as_of=now())
            v = command(self.c, "holding-review", p, ledger=c)
            with c:
                c.execute("UPDATE account_snapshot_positions SET quantity='3' WHERE symbol='999999'")
            with self.assertRaisesRegex(AppError, "version_conflict"):
                command(
                    self.c, "holding-review", p, ledger=c, key="changed", confirm=v["confirmation_digest"]
                )
            self.assertEqual(1, len(Book(self.c, now()).rows("portfolio")))

    def test_late_and_revoked_prices_do_not_erase_independent_metrics(self):
        m = self.fixture("12-market-import")
        key = next(
            r["ref"] for r in self.book.rows("market") if r["data"]["security_id"] == m["security_id"]
        )
        self.store(
            "verify",
            dict(id=key["object_id"], version=1, kind="market", outcome="revoked", reason="bad close"),
        )
        rows = []
        for n in ["14", "15"]:
            p = dict(self.fixture(n + "-valuation-run"), as_of=now())
            rows.append(command(self.c, "valuation-run", p)["computed_result"]["metrics"])
        self.assertEqual(1, sum(d["security_pe_basic"] is not None for d in rows))
        self.assertTrue(all(d["issuer_blended_pe"] is None and d["cash_after_capex"] == "50" for d in rows))

    def test_evidence_is_immutable_and_graph_is_sealed(self):
        with self.assertRaises(sqlite3.IntegrityError) as err:
            self.c.execute(
                "INSERT INTO research_links SELECT kind,oid,version,kind,oid,version,hash FROM research_versions LIMIT 1"
            )
        self.assertIn("sealed version", str(err.exception))
        with self.assertRaises(sqlite3.IntegrityError) as err:
            self.c.execute("UPDATE research_versions SET body='{}' WHERE kind='facts'")
        self.assertIn("append-only", str(err.exception))

    def test_pool_convert_and_binding(self):
        path = self.work / "topic.md"
        path.write_text("## 股票池漏斗\n| 观察 | 公司 |\n|---|---|\n|观察|合成 `000001`|\n")
        output = self.work / "pool.json"
        cli("pool-convert", "--pool", "fourth", "--version", "1", "--input", path, "--output", output)
        args = ("pool-import", "--input", output, "--db", self.path)
        receipt = cli(*args)
        self.assertIsNotNone(receipt["mappings"][0]["mapping"])
        p = self.fixture("03-identity-review")
        self.store("identity-review", dict(p, business="confirmed change"))
        with self.assertRaisesRegex(ValueError, "version_conflict"):
            cli(*args, "--confirm", receipt["receipt"])
        self.assertEqual("imported", cli(*args, "--confirm", cli(*args)["receipt"])["status"])
        self.assertTrue(path.exists())

    def test_ttm_requires_four_matching_quarters(self):
        p = self.fixture("08-facts-import")
        p.update(
            period_type="ttm",
            ttm_basis="four_comparable_quarters",
            values=dict(ordinary_profit="200", weighted_basic_shares="200"),
        )
        p["quarters"] = [
            dict(
                p,
                period_start="2024-" + a,
                period_end="2024-" + b,
                period_type="quarter",
                ordinary_profit="50",
            )
            for a, b in [("01-01", "03-31"), ("04-01", "06-30"), ("07-01", "09-30"), ("10-01", "12-31")]
        ]
        self.assertEqual(
            "200", command(self.c, "facts-import", p)["computed_result"]["values"]["ordinary_profit"]
        )
        for bad in [
            dict(scope="product"),
            dict(period_type="ytd"),
            dict(currency="HKD"),
            dict(revision_basis="restated"),
        ]:
            with self.assertRaises(AppError):
                command(
                    self.c,
                    "facts-import",
                    dict(p, quarters=[dict(p["quarters"][0], **bad), *p["quarters"][1:]]),
                )

    def test_half_day_and_directional_fx(self):
        p = self.fixture("12-market-import")
        from datetime import timedelta

        from investment_ledger.company_registry import listing
        from investment_ledger.valuation_records import market

        at = datetime.fromisoformat(p["quote_at"])
        p["session"] = "half"
        p["quote_at"] = (at - timedelta(hours=4)).isoformat()
        self.assertEqual("half", command(self.c, "market-import", p)["computed_result"]["session"])
        m = listing(self.book, p["security_id"], at)
        self.assertEqual("1.1", market(self.book, m, stamp(at), "CNY")["fx"])
        p = self.fixture("12-market-import")
        r = next(r for r in self.book.rows("market") if r["data"]["security_id"] == p["security_id"])
        p.update(market_id=r["ref"]["object_id"], fx=dict(p["fx"], base="HKD", quote="CNY", rate="0.8"))
        ref = self.store("market-import", p)["ref"]
        self.store(
            "verify",
            dict(kind="market", id=ref["object_id"], version=2, outcome="verified", reason="inverse"),
        )
        self.assertEqual("1.25", market(Book(self.c, now()), m, stamp(at), "CNY")["fx"])

    def test_hypothesis_contract_and_version(self):
        p = self.fixture("16-thesis-import")
        watch = dict(
            key="margin",
            claim="margin maintained",
            falsifier="margin contraction",
            metric_id="gross_margin",
            threshold="0.20",
            operator="lt",
            threshold_unit="ratio",
            scope="consolidated",
            period_type="annual",
            comparison_basis="reported_level",
            confirmation_count=2,
            review_cadence="annual",
            materiality="high",
        )
        p["hypotheses"].append(watch)
        p["formed_at"] = now()
        for bad in [
            dict(threshold_unit="CNY"),
            dict(period_type="quarter"),
            dict(confirmation_count=True),
            dict(scope="product"),
            dict(metric_id="undefined"),
            dict(threshold=1),
        ]:
            p["hypotheses"][-1] = dict(watch, **bad)
            with self.assertRaises(AppError):
                command(self.c, "thesis-import", p)
        p["hypotheses"][-1] = watch
        r = self.store("thesis-import", p)
        b = Book(self.c, now())
        d = b.exact(r["ref"])["data"]
        self.assertEqual("supported", d["status"])
        contract = b.exact(d["metric_definition_ref"])["data"]["definitions"]["gross_margin"]
        self.assertEqual(contract["unit"], "ratio")
        self.assertEqual(contract["period_type"], "annual")
        self.assertEqual(len(d["hypotheses"]), 2)


class ArchivedFiling(unittest.TestCase):
    def setUp(self):
        from investment_ledger.app.commands.grid import register_filing
        from investment_ledger.db import initialize
        from tests.test_company_products import RAW
        from tests.test_issuer_review import card

        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "fixture.sqlite3"
        self.conn = connect(self.path)
        self.addCleanup(self.conn.close)
        initialize(self.conn)
        self.raw = RAW
        self.sample = card("600887.SH")
        self.register = register_filing
        self.clock = FixedClock(datetime(2026, 6, 30, tzinfo=timezone.utc))
        self.register(self.conn, self.clock, self.sample, RAW, 0, True)
        self.oid = self.conn.execute("select document_id from documents").fetchone()[0]

    def test_legacy_filing_archives_bytes_and_diagnostic_is_read_only(self):
        from investment_ledger.app.queries.cockpit import filing_check
        from investment_ledger.research_store import original

        self.assertEqual(original(self.conn, self.sample["raw_sha256"]).read_bytes(), self.raw)
        before = self.conn.total_changes
        result = filing_check(Book(self.conn, now()), self.oid)
        self.assertEqual(self.conn.total_changes, before)
        self.assertEqual(result["metrics"]["cash_after_capex"], "-28")
        self.assertFalse(result["formal"])
        self.assertEqual(result, cli("filing-check", "--db", self.path, "--id", self.oid))
        self.assertEqual(0, len(Book(self.conn, now()).rows("run")))
        self.assertEqual(0, len(Book(self.conn, now()).rows("verification")))
        with self.assertRaises(ValueError):
            filing_check(Book(self.conn, "2026-06-29T00:00:00Z"), self.oid)
        (archive(self.conn) / self.sample["raw_sha256"]).write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "original"):
            filing_check(Book(self.conn, now()), self.oid)
        with self.assertRaisesRegex(ValueError, "archived content"):
            self.register(self.conn, self.clock, self.sample, self.raw, 0, True)
        self.assertEqual(1, audit.verify(self.conn).entries)

    def test_unreviewed_latest_filing_never_falls_back(self):
        from investment_ledger.app.queries.cockpit import filing_check

        self.register(
            self.conn,
            FixedClock(datetime(2026, 7, 1, tzinfo=timezone.utc)),
            self.sample,
            self.raw,
            1,
            False,
        )
        ids = [r["document_id"] for r in cli("filing-list", "--db", self.path)]
        with self.assertRaisesRegex(ValueError, "superseded"):
            filing_check(Book(self.conn, now()), ids[0])
        with self.assertRaisesRegex(ValueError, "unverified"):
            filing_check(Book(self.conn, now()), ids[1])
        self.assertEqual(
            self.oid, filing_check(Book(self.conn, self.clock.now()), ids[0])["document_ref"]["object_id"]
        )

    @unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra")
    def test_filing_review_uses_same_local_read_projection(self):
        from fastapi.testclient import TestClient

        from investment_ledger.web.app import create_app

        url = "/api/v1/research/filings/" + self.oid
        for restricted in [False, True]:
            app = create_app(db_path=self.path, bootstrap_token="synthetic", allow_remote=restricted)
            with TestClient(app, base_url="https://127.0.0.1:8787") as client:
                client.post("/api/v1/session", json={"token": "synthetic"}).raise_for_status()
                api = client.get(url)
                page = client.get("/research/filings", params={"document_id": self.oid})
                if restricted:
                    self.assertEqual((404, 404), (api.status_code, page.status_code))
                    self.assertNotIn(self.sample["raw_sha256"], api.text + page.text)
                else:
                    self.assertEqual((200, 200), (api.status_code, page.status_code))
                    self.assertEqual(api.json(), cli("filing-check", "--db", self.path, "--id", self.oid))
                    self.assertIn(self.sample["raw_sha256"], page.text)
                    self.assertIn("未保存正式估值", page.text)
                    self.assertIn("已归档财报", client.get("/research/pools").text)
                    (archive(self.conn) / self.sample["raw_sha256"]).unlink()
                    missing = client.get("/research/filings", params={"document_id": self.oid})
                    self.assertIn("检查未通过", missing.text)
                    self.assertNotIn(self.sample["raw_sha256"], missing.text)
                    (archive(self.conn) / self.sample["raw_sha256"]).write_bytes(self.raw)
