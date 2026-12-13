"""Browser-facing contracts. Every test restores a synthetic research bundle."""

import re
import unittest
from html import unescape
from datetime import datetime, timedelta
from contextlib import closing

from scripts.cockpit_demo import now
from investment_ledger.db import connect, account_reference
from investment_ledger.research_store import Book
from investment_ledger.research_recovery import validate
from tests.test_valuation_dependencies import ResearchCase
from tests.test_web import WEB_DEPS_AVAILABLE

PATH = "/research/workbench"


@unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra")
class Workbench(ResearchCase):
    def client(self, write=True, login=True, **kwargs):
        from fastapi.testclient import TestClient
        from investment_ledger.web.app import create_app

        app = create_app(
            db_path=self.root / "account.sqlite3",
            research_db=self.path,
            bootstrap_token="fixture",
            research_write=write,
            **kwargs,
        )
        c = self.enterContext(TestClient(app, base_url="http://127.0.0.1:8787"))
        if login:
            c.post("/api/v1/session", json={"token": "fixture"}).raise_for_status()
        return c

    def setUp(self):
        super().setUp()
        self.sid = self.summary["security"]

    def start(self, c, action, fields, raw=None):
        files = {"original": ("original.txt", raw, "text/plain")} if raw else None
        data = dict(action=action, csrf=c.cookies["ledger_csrf"], security=self.sid, **fields)
        return c.post(PATH + "/preview", data=data, files=files)

    def ticket(self, response):
        self.assertEqual(200, response.status_code, response.text[-650:])
        ticket = {k: unescape(v) for k, v in re.findall(r'name="(\w+)" value="([^"]*)"', response.text)}
        self.assertTrue({"ticket", "digest", "csrf"}.issubset(ticket))
        return ticket

    def submit(self, c, action, fields, raw=None):
        ticket = self.ticket(self.start(c, action, fields, raw))
        r = c.post(PATH + "/confirm", data=ticket)
        self.assertEqual(200, r.status_code, r.text[-600:])
        self.assertIn("已保存", r.text)
        return r

    def counts(self):
        return tuple(
            self.c.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in ("research_versions", "research_receipts", "audit_log", "research_links")
        )

    def test_explicit_local_write_only(self):
        for kw in (
            dict(allow_remote=True),
            dict(demo=True),
            dict(disable_cockpit=True),
            dict(read_only=True),
            dict(host="0.0.0.0"),
        ):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                self.client(**kw)
        for kw in (
            {},
            dict(allow_remote=True),
            dict(demo=True),
            dict(read_only=True),
            dict(disable_cockpit=True),
        ):
            c = self.client(False, login=False, **kw)
            self.assertEqual(404, c.get(PATH).status_code)
            for route in ("/preview", "/confirm"):
                self.assertEqual(
                    404, c.post(PATH + route, headers={"X-Forwarded-For": "127.0.0.1"}).status_code
                )
        c = self.client(login=False)
        self.assertEqual(401, c.get(PATH).status_code)
        c.post("/api/v1/session", json={"token": "fixture"}).raise_for_status()
        self.assertEqual(403, c.post(PATH + "/preview", data={"action": "feedback"}).status_code)
        self.assertEqual(
            403, c.post(PATH + "/preview", headers={"Origin": "https://example.org"}).status_code
        )
        self.assertEqual(400, self.start(c, "unknown", {}).status_code)
        self.assertEqual(
            400,
            self.start(
                c, "holding-review", dict(actor="agent", account=account_reference("fixture"))
            ).status_code,
        )

    def test_two_stage_session_conflict_and_retry(self):
        c = self.client()
        self.assertIn("研究工作台", c.get("/").text)
        self.assertIn("研究工作台", c.get(PATH, params={"security": self.sid}).text)
        baseline = self.counts()
        fields = dict(source="synthetic", published_on="2025-01-02", locator="note 3")
        ticket = self.ticket(self.start(c, "evidence-import", fields, b"synthetic bytes"))
        self.assertEqual(baseline, self.counts())
        other = self.client()
        for bad in (dict(ticket, digest="tampered"), dict(ticket, raw="injected")):
            self.assertGreaterEqual(c.post(PATH + "/confirm", data=bad).status_code, 400)
        self.assertGreaterEqual(
            other.post(PATH + "/confirm", data=dict(ticket, csrf=other.cookies["ledger_csrf"])).status_code,
            400,
        )
        self.assertEqual(baseline, self.counts())
        c.post(PATH + "/confirm", data=ticket).raise_for_status()
        done = self.counts()
        self.assertEqual((1, 1, 1), tuple(a - b for a, b in zip(done[:3], baseline[:3])))
        c.post(PATH + "/confirm", data=ticket).raise_for_status()
        self.assertEqual(done, self.counts())
        ticket = self.ticket(self.start(c, "evidence-import", fields, b"other"))
        self.submit(c, "evidence-import", fields, b"concurrent")
        self.assertEqual(409, c.post(PATH + "/confirm", data=ticket).status_code)

    def test_workflow_no_ledger_changes(self):
        c = self.client()
        account = account_reference("fixture")

        def rows(kind):
            return Book(self.c, now()).rows(kind)

        def ledger_state():
            with closing(connect(self.root / "account.sqlite3")) as ledger:
                return list(ledger.iterdump())

        unchanged = ledger_state()
        self.submit(
            c,
            "evidence-import",
            dict(source="synthetic", locator="p3", published_on="2025-01-01"),
            b"fixture revenue",
        )
        eid = rows("evidence")[-1]["ref"]["object_id"]
        self.submit(
            c, "verify", dict(kind="evidence", id=eid, version="1", outcome="verified", reason="p3")
        )
        self.submit(
            c,
            "facts-import",
            dict(
                evidence_id=eid,
                period_start="2023-01-01",
                period_end="2023-12-31",
                currency="CNY",
                multiplier="1",
                policy="operating",
                revision_basis="initial",
                accounting_standard="fixture",
                locator="p3",
                revenue="10",
                cost="7",
            ),
        )
        fid = rows("facts")[-1]["ref"]["object_id"]
        self.submit(c, "verify", dict(kind="facts", id=fid, version="1", outcome="verified", reason="p3"))
        due = (datetime.fromisoformat(now()).date() + timedelta(days=60)).isoformat()
        thesis = dict(
            evidence_id=eid,
            headline="Sales",
            drivers="volume",
            risks="mix",
            reason="p3",
            claim="sales growing",
            falsifier="sales falling",
            materiality="high",
            status="supported",
            stance="support",
            horizon_months="24",
            review_due=due,
            metric_id="gross_margin",
            threshold="0.4",
            expected_low="0.4",
            expected_high="0.5",
            operator="lt",
            confirmation_count="1",
            review_cadence="annual",
        )
        plan = self.start(c, "thesis-import", thesis)
        self.assertIn("000001 · L2", plan.text)
        self.assertIn("00001 · L2", plan.text)
        self.assertNotIn("000001 · L1", plan.text)
        self.submit(c, "thesis-import", thesis)
        tid = rows("thesis")[-1]["ref"]["object_id"]
        self.submit(c, "thesis-import", dict(thesis, thesis_id=tid, base_version="1", headline="Revisited"))
        self.assertEqual(2, Book(self.c, now()).get("thesis", tid)["ref"]["version"])
        old = now()
        self.submit(c, "review-open", dict(evidence_id=eid, thesis_id=tid, locator="p3", reason="margin"))
        item = rows("item")[-1]["ref"]["object_id"]
        self.submit(
            c,
            "feedback",
            dict(
                item_id=item,
                outcome="confirmed_challenge",
                note="missed target",
                review_due=due,
                base_version="2",
            ),
        )
        self.assertEqual("challenged", Book(self.c, now()).get("thesis", tid)["data"]["status"])
        self.assertEqual("supported", Book(self.c, old).get("thesis", tid)["data"]["status"])
        self.submit(c, "holding-review", dict(account=account))
        self.assertEqual(2, len(rows("portfolio")))
        self.assertEqual(unchanged, ledger_state())
        self.assertEqual(4, validate(self.c)["runs"])

    def test_workbench_chromium_form_policy_and_forbidden_origins(self):
        c = self.client()
        self.assertEqual("same-origin", c.get(PATH).headers["referrer-policy"])
        self.assertEqual("no-referrer", c.get("/").headers["referrer-policy"])
        for origin in ("null", "https://example.org", "http://127.0.0.1:9090"):
            r = c.post(
                PATH + "/preview", data={"csrf": c.cookies["ledger_csrf"]}, headers={"Origin": origin}
            )
            self.assertEqual(403, r.status_code)

    def test_browser_reprice_and_withdraw_without_rewriting_previous_run(self):
        from decimal import Decimal
        from tests.test_valuation_form import APPROVE, Controls

        c = self.client()
        old = Book(self.c, now()).rows("run")[2]
        tid = old["data"]["primary_thesis_ref"]["object_id"]
        self.save("thesis-import", dict(self.fixture(16), thesis_id=tid, base_version=2, formed_at=now()))
        page = c.get(PATH, params=dict(security=self.sid, run_id=old["ref"]["object_id"]))
        forms = re.findall(r'<form class="entry".*?</form>', page.text, re.S)
        controls = Controls(next(f for f in forms if 'name="action" value="valuation-run"' in f))
        fields = {k: v for k, v in controls.fields.items() if k not in ("csrf", "action", "security")}
        self.assertEqual("L2", fields["analysis_level"])
        self.assertFalse(fields["primary_thesis"])
        self.assertTrue(all(not fields[k] for k in APPROVE))
        fields.update(
            APPROVE,
            primary_thesis=controls.choices["primary_thesis"][-1],
            formed_at=now(),
            base_fcff_1="210",
            review_note="审阅三情景",
        )
        before = self.counts()
        preview = self.start(c, "valuation-run", fields)
        ticket = self.ticket(preview)
        self.assertEqual(before, self.counts())
        self.assertIn("审阅三情景", preview.text)
        c.post(PATH + "/confirm", data=ticket).raise_for_status()
        current = self.row(index=-1)
        self.assertEqual(3, current["data"]["primary_thesis_ref"]["version"])
        self.assertGreater(Decimal(current["metric_status"]["cases.base.fair_price"]["value"]), Decimal(10))
        self.assertEqual(old, Book(self.c, now()).exact(old["ref"]))
        self.submit(
            c,
            "valuation-review",
            dict(run_id=current["ref"]["object_id"], outcome="withdrawn", note="现金流需复查"),
        )
        self.assertFalse(self.row(index=-1)["usable"])
        self.assertIn("withdrawn", self.row(index=-1)["limitations"])
        self.assertEqual(5, validate(self.c)["runs"])

    def test_review_market_proof_and_impact(self):
        c = self.client()
        fields = {
            k: self.a[k]
            for k in (
                "evidence_id",
                "quote_at",
                "coverage_until",
                "session",
                "calendar_version",
                "calendar_locator",
                "action_locator",
                "share_locator",
                "price_locator",
            )
        }
        fields.update({"shares_" + k: v for k, v in self.a["class_shares"].items()})
        fields.update(price="25", market_id=self.market_ref(self.a)["object_id"])
        self.assertEqual(400, self.start(c, "market-import", fields).status_code)
        self.submit(c, "market-import", dict(fields, checked="yes"))
        r = self.market_ref(self.a)
        self.assertEqual(2, r["version"])
        self.assertEqual("unverified", Book(self.c, now()).decision(r)[0])
        p = self.start(
            c,
            "verify",
            dict(kind="market", id=r["object_id"], version="2", outcome="verified", reason="verified"),
        )
        ticket = self.ticket(p)
        self.assertIn("25 CNY", p.text)
        self.assertIn("需留意的已保存估值", p.text)
        self.assertIn("<dd>verified</dd>", p.text)
        c.post(PATH + "/confirm", data=ticket).raise_for_status()
        self.assertEqual("verified", Book(self.c, now()).decision(r)[0])
        self.assertFalse(self.row()["metric_status"]["security_pe_basic"]["usable"])

    def test_restricted_dashboard_and_credentials_separated_even_with_same_secret(self):
        for kw in (dict(allow_remote=True), dict(demo=True), dict(disable_cockpit=True)):
            c = self.client(write=False, **kw)
            for path in (PATH, "/api/v1/research/today"):
                self.assertEqual(404, c.get(path, headers={"X-Forwarded-For": "127.0.0.1"}).status_code)
        path = self.root / "secret"
        reader = self.client(write=False, secret_path=path)
        writer = self.client(login=False, secret_path=path)
        writer.cookies.update(reader.cookies)
        self.assertEqual(401, writer.get(PATH).status_code)

    def test_expiry_and_indirect_evidence_dependents(self):
        from unittest.mock import patch

        c = self.client()
        before = self.counts()
        proof = self.fixture(16)["sources"][0]["id"]
        fields = dict(kind="evidence", id=proof, version="1", outcome="revoked", reason="检查依赖链")
        with patch("investment_ledger.web.workbench.monotonic", return_value=100):
            r = self.start(c, "verify", fields)
            ticket = self.ticket(r)
        self.assertIn("000001 · L2", r.text)
        self.assertIn("00001 · L2", r.text)
        with patch("investment_ledger.web.workbench.monotonic", return_value=1001):
            self.assertEqual(409, c.post(PATH + "/confirm", data=ticket).status_code)
        self.assertEqual(before, self.counts())
