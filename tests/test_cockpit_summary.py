"""A small current view must not ship the entire history to the home page."""

import unittest
from contextlib import closing

from scripts.cockpit_demo import cli, now
from investment_ledger.app.queries.cockpit import cockpit
from investment_ledger.db import connect, account_reference
from investment_ledger.research_store import Book
from tests.test_valuation_dependencies import ResearchCase
from tests.test_web import WEB_DEPS_AVAILABLE


class Summary(ResearchCase):
    def test_reads_are_shared_only_within_one_query(self):
        with closing(connect(self.root / "account.sqlite3")) as ledger:
            selects = []
            self.c.set_trace_callback(
                lambda s: selects.append(1) if s.lstrip().upper().startswith(("SELECT", "WITH")) else None
            )
            try:
                view = cockpit(Book(self.c, now()), ledger, "fixture")
            finally:
                self.c.set_trace_callback(None)
            self.assertLess(len(selects), 450)
            self.assertEqual(2, len(view["opportunities"]))
            self.market(dict(self.a, price="30"), revision=True)
            fresh = cockpit(Book(self.c, now()), ledger, "fixture")
            self.assertTrue(any(c["pe"] is None for c in fresh["opportunities"]))
            self.assertTrue(all(c["pe"] is not None for c in view["opportunities"]))

    @unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra")
    def test_bounded_summary_and_frozen_history(self):
        from fastapi.testclient import TestClient
        from investment_ledger.web.app import create_app

        ledger = self.root / "account.sqlite3"
        app = create_app(db_path=ledger, research_db=self.path, read_only=True, bootstrap_token="local")
        with TestClient(app, base_url="http://127.0.0.1:8787") as c:
            c.post("/api/v1/session", json={"token": "local"}).raise_for_status()
            path = "/api/v1/research/today"
            account = dict(account=account_reference("fixture"))
            cutoff = now()
            first = c.get(path, params={**account, "as_of": cutoff})
            first.raise_for_status()
            self.assertEqual(1, first.json()["history_total"])

            def add_review(i):
                args = (
                    "holding-review",
                    "--db",
                    ledger,
                    "--research-db",
                    self.path,
                    "--account",
                    "fixture",
                    "--as-of",
                    now(),
                )
                d = cli(*args)["confirmation_digest"]
                cli(*args, "--confirm", d, "--key", "review-" + str(i))

            for i in range(9):
                add_review(i)
            recent = c.get(path, params=account)
            page = recent.json()
            self.assertEqual(10, page["history_total"])
            self.assertEqual(5, len(page["history"]))
            self.assertLess(len(recent.content), len(first.content) + 30000)
            self.assertLess(len(recent.content), 100000)
            self.assertEqual(first.json(), c.get(path, params={**account, "as_of": cutoff}).json())
            older = c.get(path, params={**account, "history_page": 2}).json()
            self.assertEqual(first.json()["history"][0], older["history"][0])
            self.assertLess(older["history"][-1]["recorded_at"], page["history"][0]["recorded_at"])
            self.assertEqual(400, c.get(path, params={**account, "history_page": 0}).status_code)
            empty = c.get(path, params={"account": account_reference("empty")}).json()
            self.assertEqual(0, empty["history_total"])
            with self.subTest("compatibility"):
                full = c.get("/api/v1/research/cockpit", params=account).json()
                self.assertEqual(10, len(full["history"]))
                self.assertEqual(page["health"], full["health"])
                self.assertIn("snapshot_data", full["history"][0]["data"])

            for i in range(9, 99):
                add_review(i)
            hundred = c.get(path, params=account)
            self.assertEqual(100, hundred.json()["history_total"])
            self.assertEqual(5, len(hundred.json()["history"]))
            self.assertLess(len(hundred.content), len(recent.content) + 5000)
            self.assertEqual(first.json(), c.get(path, params={**account, "as_of": cutoff}).json())
