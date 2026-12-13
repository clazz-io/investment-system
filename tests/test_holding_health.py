"""Synthetic A/H holdings, frozen research and the local daily view."""

from contextlib import closing
from copy import deepcopy
from html import unescape
import re
import unittest
from urllib.parse import parse_qs, urlsplit

from investment_ledger.app.queries.cockpit import cockpit, portfolio
from investment_ledger.app.queries.holding_health import holding_health
from investment_ledger.db import account_reference, connect
from investment_ledger.research_store import Book
from scripts.cockpit_demo import now
from tests.test_valuation_dependencies import ResearchCase
from tests.test_web import WEB_DEPS_AVAILABLE


class HoldingHealth(ResearchCase):
    def setUp(self):
        super().setUp()
        self.ledger = self.enterContext(closing(connect(self.root / "account.sqlite3")))
        self.before = Book(self.c, self.summary["before"])
        self.after = Book(self.c, self.summary["as_of"])
        self.frozen = self.after.rows("portfolio")

    def test_feedback_changes_two_scenarios_one_company_and_no_open_cards(self):
        before = cockpit(self.before, self.ledger, "fixture")
        after = cockpit(self.after, self.ledger, "fixture")
        saved = deepcopy(after)
        writes = self.c.total_changes, self.ledger.total_changes
        for book, focus, valid, pending in ((self.before, before, 2, 0), (self.after, after, 0, 2)):
            health = focus["health"]
            self.assertEqual(health, holding_health(book, focus["portfolio"], focus["history"]))
            self.assertEqual("partial", health["state"])
            counts = health["coverage"]
            self.assertEqual(3, counts["known_positions"])
            self.assertEqual(2, counts["identity_verified"])
            self.assertEqual(["999999"], health["unidentified"])
            self.assertEqual(2, counts["financial_verified"])
            self.assertEqual(2, counts["l1_usable"])
            self.assertEqual(valid, counts["l2_usable"])
            self.assertEqual(pending, counts["revaluation_required"])
            self.assertEqual(0, focus["review_counts"]["manual"]["open"])
            self.assertEqual(0, health["company_counts"]["pending_verification"])
            self.assertEqual(1, health["company_counts"]["total"])
            self.assertEqual(int(bool(pending)), health["company_counts"]["material_counterexample"])
            self.assertEqual(int(bool(pending)), health["company_counts"]["assumption_changed"])
        self.assertEqual(1, len(health["priorities"]))
        issue = health["priorities"][0]
        self.assertCountEqual(["000001", "00001.HK"], issue["actions"]["revalue"])
        self.assertCountEqual(["000001", "00001.HK"], issue["actions"]["counterexample"])
        self.assertIn("thesis", [change["kind"] for change in issue["changes"]])
        self.assertIn("l2", [change["kind"] for change in issue["changes"]])
        self.assertEqual(saved, after)
        self.assertEqual(writes, (self.c.total_changes, self.ledger.total_changes))

    def test_financial_coverage_needs_current_verification_even_when_runs_exist(self):
        for fact in self.after.rows("facts"):
            self.verify(fact["ref"], "revoked")
        latest = cockpit(Book(self.c, now()), self.ledger, "fixture")["health"]
        self.assertEqual(0, latest["coverage"]["financial_verified"])
        self.assertEqual(1, latest["company_counts"]["pending_verification"])
        old = cockpit(self.after, self.ledger, "fixture")["health"]
        self.assertEqual(2, old["coverage"]["financial_verified"])
        self.assertEqual(0, old["company_counts"]["pending_verification"])

    def test_changed_scenario_inputs_identify_only_the_affected_security(self):
        current = portfolio(self.before, self.ledger, "fixture", {})
        frozen = dict(recorded_at=self.before.at, data=deepcopy(current))
        position = next(p for p in current["positions"] if p["security_id"])
        run = next(r for r in position["valuations"] if r["data"]["analysis_level"] == "L2")
        run["assumptions"]["cases"]["base"]["wacc"] = "0.12"
        focus = holding_health(self.before, current, [frozen])
        self.assertEqual(1, focus["company_counts"]["assumption_changed"])
        issue = focus["priorities"][0]
        self.assertEqual([position["symbol"]], issue["actions"]["assumptions"])
        self.assertEqual(["assumptions"], [c["kind"] for c in issue["changes"]])
        self.assertEqual([position["symbol"]], issue["changes"][0]["symbols"])

    def test_latest_frozen_state_is_not_a_fresh_alert_and_gaps_are_not_new_runs(self):
        current = portfolio(self.after, self.ledger, "fixture", {})
        base = dict(recorded_at=self.after.at, data=deepcopy(current))
        health = holding_health(self.after, current, [*self.frozen, base])
        self.assertEqual([], health["priorities"][0]["changes"])
        self.assertEqual(1, health["company_counts"]["material_counterexample"])
        self.assertEqual(2, health["coverage"]["revaluation_required"])
        other = dict(base, data=dict(current, account_ref="another"))
        self.assertIsNone(holding_health(self.after, current, [other])["baseline"])
        for row in current["positions"]:
            row["valuations"] = []
        health = holding_health(self.after, current, [])
        self.assertEqual(0, health["coverage"]["revaluation_required"])
        self.assertEqual(0, health["coverage"]["l1_usable"])
        self.assertEqual(0, health["coverage"]["l2_usable"])
        self.assertEqual(2, health["coverage"]["financial_verified"])
        self.assertFalse(health["priorities"][0]["changes"])

    def test_partial_metrics_and_single_class_review_are_not_whole_run_flags(self):
        current = portfolio(self.before, self.ledger, "fixture", {})
        first, second = [p for p in current["positions"] if p["security_id"]]
        first["valuations"] = [r for r in first["valuations"] if r["data"]["analysis_level"] == "L2"]
        scenarios = first["valuations"][0]
        scenarios["metric_status"]["cases.bear.fair_price"].update(usable=False, limitations=["withdrawn"])
        for run in second["valuations"]:
            run.update(usable=False, valuation_review_required=True)
            run["metric_status"]["issuer_blended_pe"].update(usable=False, limitations=["new_market_data"])
        health = holding_health(self.before, current, [])
        self.assertEqual(1, health["coverage"]["l1_usable"])
        self.assertEqual(1, health["coverage"]["l2_usable"])
        self.assertEqual(1, health["coverage"]["revaluation_required"])
        self.assertEqual([first["symbol"]], health["priorities"][0]["actions"]["revalue"])
        self.assertEqual(0, health["company_counts"]["material_counterexample"])

    def test_open_manual_card_counts_once_per_company_and_is_not_a_challenge(self):
        book = Book(self.c, self.after.rows("item")[0]["recorded_at"])
        focus = cockpit(book, self.ledger, "fixture")
        health = holding_health(book, focus["portfolio"], focus["history"])
        self.assertEqual(1, focus["review_counts"]["manual"]["open"])
        self.assertEqual(1, health["company_counts"]["pending_verification"])
        self.assertEqual(["volume fell"], health["priorities"][0]["manual_reasons"])
        self.assertEqual(0, health["company_counts"]["assumption_changed"])
        self.assertEqual(0, health["company_counts"]["material_counterexample"])
        self.assertEqual(2, health["coverage"]["l2_usable"])

    def test_unknown_is_not_an_empty_account(self):
        missing = portfolio(self.after, self.ledger, "empty", {})
        for selected in (None, missing, dict(missing, coverage={"known_positions": 0})):
            health = holding_health(self.after, selected, self.frozen)
            self.assertEqual("unknown", health["state"])
            self.assertIsNone(health["coverage"]["known_positions"])
            self.assertIsNone(health["company_counts"]["total"])
            self.assertEqual([], health["priorities"])
        empty = dict(missing, snapshot_ref={"version": 1}, coverage={"known_positions": 0}, limitations=[])
        health = holding_health(self.after, empty, self.frozen)
        self.assertEqual("empty", health["state"])
        self.assertEqual(0, health["coverage"]["known_positions"])
        self.assertEqual(0, health["company_counts"]["total"])

    @unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra")
    def test_today_is_scoped_to_the_selected_account_and_time_not_the_queue(self):
        from fastapi.testclient import TestClient
        from investment_ledger.web.app import create_app

        app = create_app(
            db_path=self.root / "account.sqlite3",
            research_db=self.path,
            bootstrap_token="synthetic",
            read_only=True,
        )
        client = self.enterContext(TestClient(app, base_url="http://127.0.0.1:8787"))
        client.post("/api/v1/session", json={"token": "synthetic"}).raise_for_status()

        def home(account, book):
            response = client.get(
                "/",
                params=dict(
                    account=account_reference(account), as_of=book.at, queue="event", status="closed"
                ),
            )
            response.raise_for_status()
            return response.text

        before = home("fixture", self.before)
        self.assertNotIn("volume fell", before)
        self.assertNotIn("逻辑受挑战", before)
        after = home("fixture", self.after)
        self.assertEqual(1, after.count("volume fell"))
        self.assertIn("逻辑受挑战", after)
        self.assertIn("全账户覆盖未知", after)
        self.assertNotIn("/research/workbench", after)
        self.assertLess(after.index("volume fell"), after.index("<h2>研究机会</h2>"))
        for symbol in ("000001", "00001.HK", "999999"):
            self.assertIn(symbol, after)
        empty = home("empty", self.after)
        self.assertIn("持仓未知", empty)
        self.assertNotIn("已知空仓", empty)
        self.assertNotIn("volume fell", empty)
        self.assertNotIn("逻辑受挑战", empty)

    @unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra")
    def test_focus_renders_company_action_cutoff_write_gate_and_paging(self):
        from starlette.requests import Request
        from investment_ledger.web.app import _templates

        focus = cockpit(self.after, self.ledger, "fixture")
        view = focus["portfolio"]
        focus.update(history_total=11, history_page=2)
        params = b"account=sample&queue=manual&status=open&as_of=2026-01-02&history_page=2"
        request = Request(dict(type="http", path="/", query_string=params, headers=[]))
        template = _templates.get_template("research_focus.html")
        html = template.render(request=request, focus=focus, can_write=False)
        self.assertNotIn("/research/workbench", html)
        self.assertIn("监控覆盖不足，尚无法判断是否有重要变化", html)
        self.assertIn("自上次冻结复核以来", html)
        self.assertIn("手工待办 0", html)
        self.assertIn("受挑战", html)
        self.assertIn("volume fell", html)
        self.assertIn("待重估", html)
        self.assertIn("身份待核验", html)
        self.assertIn("999999", html.split("今日重大变化与待办")[1].split("逐只核对")[0])
        self.assertNotIn("估值覆盖 2 / 3", html)
        self.assertNotIn("暂无重大变化", html)
        links = [
            parse_qs(urlsplit(unescape(url)).query)
            for url in re.findall('href="([^"]*history_page=[^"]*)"', html)
        ]
        self.assertCountEqual([["1"], ["3"]], [link.pop("history_page") for link in links])
        for link in links:
            self.assertEqual(parse_qs(params.decode().split("&history_page")[0]), link)
        writable = template.render(request=request, focus=focus, can_write=True)
        self.assertIn("/research/workbench?account=" + view["account_ref"], writable)

    def test_margin_alone_needs_a_price_refresh_not_a_model_revision(self):
        current = portfolio(self.before, self.ledger, "fixture", {})
        p = next(p for p in current["positions"] if p["security_id"])
        run = next(r for r in p["valuations"] if r["data"]["analysis_level"] == "L2")
        run["metric_status"]["cases.base.margin"].update(usable=False, limitations=["new_market_data"])
        health = holding_health(self.before, current, [])
        self.assertEqual(1, health["coverage"]["l2_usable"])
        self.assertEqual(0, health["coverage"]["revaluation_required"])
        self.assertEqual(1, health["coverage"]["margin_refresh"])
        actions = health["priorities"][0]["actions"]
        self.assertEqual([p["symbol"]], actions["refresh_margin"])
        self.assertNotIn("revalue", actions)
        run["metric_status"]["cases.base.fair_price"].update(
            usable=False, limitations=["share_counts_changed"]
        )
        health = holding_health(self.before, current, [])
        self.assertEqual(1, health["coverage"]["revaluation_required"])
        self.assertEqual(0, health["coverage"]["margin_refresh"])
        self.assertEqual([p["symbol"]], health["priorities"][0]["actions"]["check_classes"])
