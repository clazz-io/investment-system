import json
from datetime import datetime, timezone
from pathlib import Path

from investment_ledger.holding_research import holding_research
from investment_ledger.opportunities import compare
from investment_ledger.research_pools import preview, save
from tests.test_app import AppFixture

SCENARIOS = Path(__file__).parents[1] / "examples/synthetic/research/scenarios.json"


class ResearchCycleTests(AppFixture):
    def setUp(self):
        super().setUp()
        self.seed_verified_snapshot()
        self.doc = json.loads(SCENARIOS.read_text().replace("2025-01-03", "2026-01-03"))
        self.hk = self.doc["companies"][1]
        self.hk["market_checks"] = dict(self.hk["quote"], session="open", actions_reconciled=True)
        self.cards, self.receipt = preview(
            json.dumps(
                dict(
                    pool="synthetic components",
                    version=1,
                    source="fixture",
                    members=[
                        dict(
                            exchange=r["exchange"],
                            code=r["code"],
                            name="fixture issuer",
                            group="core",
                            stage="review",
                            thesis="volume rises",
                            falsifier="volume falls",
                            watch_metric="volume",
                            watch_direction="down",
                        )
                        for r in self.doc["companies"]
                    ],
                )
            )
        )
        save(self.conn, self.cards, self.receipt, datetime(2025, 1, 1, tzinfo=timezone.utc))

    def test_margins_fx_history_and_duplicates(self):
        rows = compare(self.doc)
        self.assertEqual([0, 0, None], [float(r["margin"]) if r["margin"] else None for r in rows])
        self.assertEqual(100, float(rows[0]["cases"]["base"]["ev"]))
        self.assertIsNone(rows[0]["pe"])
        self.assertIsNone(rows[0]["historical_pe"]["percentile"])
        self.doc["companies"].append(self.hk)
        self.assertEqual(2, sum(r.get("reason") == "duplicate security" for r in compare(self.doc)))

    def test_ledger_and_hk_read_only_chain(self):
        def by_exchange():
            return {r["exchange"]: r for r in holding_research(self.conn, "a1", self.doc)["comparisons"]}

        rows = by_exchange()
        self.assertEqual("holding", rows["SZSE"]["role"])
        self.assertEqual("HKEX", rows["SZSE"]["candidate_comparison"]["exchange"])
        self.assertEqual("volume falls", rows["HKEX"]["cards"][0]["falsifier"])
        for field, bad in (("session", "closed"), ("actions_reconciled", False)):
            original = self.hk["market_checks"][field]
            self.hk["market_checks"][field] = bad
            self.assertIsNone(by_exchange()["HKEX"]["margin"])
            self.hk["market_checks"][field] = original
        self.hk["fx"]["at"] = "2026-01-02T08:00:00Z"
        self.assertIsNone(by_exchange()["HKEX"]["margin"])

    def test_local_cli_loop_late_retry_and_review(self):
        from contextlib import redirect_stdout
        from io import StringIO

        from investment_ledger.cli import main
        from investment_ledger.research_cycle import collect, reviews

        def cli(*args):
            out = StringIO()
            with redirect_stdout(out):
                self.assertEqual(0, main(["research", *args, "--db", str(self.db_path)]))
            return json.loads(out.getvalue())

        scenario = self.root / "scenario.json"
        scenario.write_text(json.dumps(self.doc))
        holding = cli("holding-review", "--account", "a1", "--input", str(scenario))
        self.assertEqual("2026-01-02", holding["ledger_day"])
        file = SCENARIOS.with_name("announcement.json")
        self.assertEqual(3, cli("collect", "--input", str(file))["created"])
        self.assertEqual("duplicate", cli("collect", "--input", str(file))["status"])
        items = cli("review-items")
        self.assertEqual(3, len(items))
        target = items[0]
        original = cli("review-original", "--id", target["id"])
        self.assertEqual(file.read_text(), original["original"])
        self.assertEqual(target["evidence"]["original_sha256"], original["sha256"])
        self.assertEqual(2, target["evidence"]["hypothesis_hits"][0]["line"])
        self.assertEqual(["pool_theme"], target["evidence"]["matched_by"])
        self.assertEqual("volume rises", target["card"]["thesis"])
        args = ("review-item", "--id", target["id"], "--outcome", "dismissed", "--note", "synthetic review")
        self.assertEqual("reviewed", cli(*args)["status"])
        self.assertEqual("already_reviewed", cli(*args)["status"])
        from investment_ledger.app import audit

        self.assertTrue(audit.verify(self.conn).ok)
        self.assertEqual(
            ["research.pool_import", "research.collect", "research.review"],
            [
                r[0]
                for r in self.conn.execute(
                    "SELECT action FROM audit_log WHERE action LIKE 'research.%' ORDER BY seq"
                )
            ],
        )
        self.assertEqual([], cli("review-items", "--as-of", "2024-01-01T00:00:00Z"))
        event = json.loads(file.read_text())
        event.update(body="changed")
        with self.assertRaisesRegex(ValueError, "revision"):
            collect(self.conn, json.dumps(event), self.clock)
        event.update(event_id="late-filing", kind="filing", exchange="HKEX", code="1")
        del event["theme"]
        self.assertEqual(1, collect(self.conn, json.dumps(event), self.clock)["created"])
        received = reviews(self.conn, self.clock.now().isoformat())
        self.assertEqual("HKEX", received[0]["card"]["exchange"])

    def test_existing_release_bridge_and_retry(self):
        from investment_ledger.research_cycle import refresh_events
        from investment_ledger.research_refresh import register_context
        from tests.test_research_refresh import RETAIL, URL, retail

        register_context(self.conn, self.clock, RETAIL, URL, retail())
        args = (self.conn, RETAIL, "synthetic components", self.clock)
        self.assertEqual(3, refresh_events(*args)[0]["created"])
        self.assertEqual([], refresh_events(*args))

    def test_history_and_negative_fcff(self):
        row = self.doc["companies"][0]
        row.update(parent_profit="10", annual_fcff="-1")
        row["annual_pe"] = [
            dict(
                source="fixture",
                locator=f"year {year}",
                known_at=row["known_at"],
                period_end=f"{year}-12-31",
                pe="8",
            )
            for year in range(2019, 2024)
        ]
        row["scenarios"]["bear"]["fcff"][0] = "-2"
        result = next(r for r in compare(self.doc) if r["exchange"] == "SZSE")
        self.assertEqual("1", result["historical_pe"]["percentile"])
        self.assertEqual("negative", result["fcff_status"])
        self.assertLess(float(result["trailing_fcff_yield"]), 0)
        row["scenarios"]["base"]["fcff"][2] = "-2"
        self.assertIsNone(next(r for r in compare(self.doc) if r["exchange"] == "SZSE")["margin"])
