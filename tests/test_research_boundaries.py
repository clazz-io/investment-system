"""Synthetic regressions for the boundaries between M1–M4 and the ledger."""

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from investment_ledger.app import audit
from investment_ledger.app.ports import FixedClock
from investment_ledger.app.uow import connect_readonly
from investment_ledger.db import connect, initialize
from investment_ledger.holding_research import holding_research
from investment_ledger.macro_data import ingest_observations
from investment_ledger.opportunities import compare
from investment_ledger.research_cycle import (
    collect,
    decide,
    original,
    refresh_events,
    reviews,
)
from investment_ledger.research_pools import preview, queue, save
from tests.test_app import AppFixture

FIXTURES = Path(__file__).parents[1] / "examples" / "synthetic" / "research"


class ResearchBoundaries(AppFixture):
    def setUp(self):
        super().setUp()
        self.start = datetime(2025, 1, 1, tzinfo=UTC)
        self.pool, self.receipt = preview((FIXTURES / "pool.json").read_text())
        self.event = (FIXTURES / "announcement.json").read_text()
        self.doc = json.loads((FIXTURES / "scenarios.json").read_text().replace("2025-01-03", "2026-01-03"))

    def import_pool(self):
        return save(self.conn, self.pool, self.receipt, self.start)

    def test_save_rechecks_preview_after_mutation(self):
        self.pool["members"][0]["name"] = "changed after preview"
        with self.assertRaises(ValueError):
            self.import_pool()
        self.assertEqual([], queue(self.conn, self.start))

    def test_pool_is_audited_once_and_snapshot_is_immutable(self):
        self.assertEqual("imported", self.import_pool())
        self.assertEqual("already_imported", self.import_pool())
        self.assertEqual(
            1,
            self.conn.execute("SELECT count(*) FROM audit_log WHERE subject_type='research_pool'").fetchone()[
                0
            ],
        )
        with self.assertRaises(sqlite3.IntegrityError), self.conn:
            self.conn.execute("UPDATE research_pool_cards SET name='tampered'")
        self.assertTrue(audit.verify(self.conn).ok)

    def test_pool_cannot_replace_history_before_prior_import(self):
        self.import_pool()
        later, receipt = preview(json.dumps(dict(self.pool, version=2, members=self.pool["members"][:1])))
        with self.assertRaises(ValueError):
            save(self.conn, later, receipt, self.start - timedelta(seconds=1))
        save(self.conn, later, receipt, self.start + timedelta(microseconds=1))
        self.assertEqual(2, len(queue(self.conn, self.start)))
        self.assertEqual(1, len(queue(self.conn, self.start + timedelta(seconds=1))))

    def test_stale_rebuilt_snapshot_has_no_comparison_or_weight(self):
        self.seed_verified_snapshot()
        self.import_pool()
        doc = json.loads(json.dumps(self.doc).replace("2026-01-03", "2026-01-08"))
        report = holding_research(self.conn, "a1", doc)
        self.assertTrue(all(r["role"] == "unknown" for r in report["comparisons"]))
        self.assertIn("snapshot_stale", report["holdings_reasons"])
        self.assertFalse(any(r.get("candidate_comparison") for r in report["comparisons"]))
        self.assertTrue(
            all(r["holding"] is None or r["holding"]["weight"] is None for r in report["comparisons"])
        )

    def test_holding_without_card_is_uncovered_even_with_a_scenario(self):
        self.seed_verified_snapshot()
        report = holding_research(self.conn, "a1", self.doc)
        self.assertEqual(["000001"], [r["code"] for r in report["uncovered_holdings"]])

    def test_separate_read_only_ledger_and_pool(self):
        self.seed_verified_snapshot()
        path = self.root / "research.db"
        research = connect(path)
        initialize(research)
        save(research, self.pool, self.receipt, self.start)
        research.close()
        ledger = connect_readonly(self.db_path)
        self.addCleanup(ledger.close)
        cards = connect_readonly(path)
        self.addCleanup(cards.close)
        report = holding_research(ledger, "a1", self.doc, research_conn=cards)
        position = next(r for r in report["comparisons"] if r["exchange"] == "SZSE")
        self.assertEqual(("holding", self.receipt), (position["role"], position["cards"][0]["receipt"]))
        self.assertEqual([], queue(ledger, self.start))
        self.assertEqual(0, ledger.total_changes + cards.total_changes)

    def test_bad_root_is_a_validation_error_and_bad_forecast_is_unranked(self):
        for broken in ({}, {"as_of": self.doc["as_of"]}, dict(self.doc, companies=[])):
            with self.assertRaises(ValueError):
                compare(broken)
        self.doc["companies"][0]["scenarios"]["bull"]["fcff"] = ["1", "1", "1"]
        invalid = next(r for r in compare(self.doc) if r["exchange"] == "SZSE")
        self.assertIsNone(invalid["margin"])
        self.assertIn("unordered", invalid["reason"])

    def test_decision_cannot_be_visible_before_original(self):
        self.import_pool()
        collect(self.conn, self.event, self.clock)
        now = self.clock.now()
        row = reviews(self.conn, now.isoformat())[0]
        before = FixedClock(now - timedelta(seconds=1))
        with self.assertRaises(ValueError):
            decide(self.conn, row["id"], "dismissed", "early", before)
        self.assertEqual("pending", reviews(self.conn, now.isoformat())[0]["outcome"])
        later = FixedClock(now + timedelta(seconds=1))
        decide(self.conn, row["id"], "dismissed", "checked", later)
        self.assertEqual("pending", reviews(self.conn, now.isoformat())[0]["outcome"])
        self.assertEqual(self.event, original(self.conn, row["id"], now.isoformat())["original"])
        with self.assertRaises(sqlite3.IntegrityError), self.conn:
            self.conn.execute("DELETE FROM research_inbox")

    def test_refresh_respects_late_revisions_and_unverified_previous_period(self):
        self.import_pool()

        def send(end, known, value, revision=0, status="verified"):
            record = dict(
                period_end=end,
                value=value,
                revision=revision,
                known_at=known,
                published_at=known,
                verification_status=status,
                source_record_id=f"fixture-{end}-{revision}",
                source_name="synthetic",
            )
            ingest_observations(self.conn, self.clock, self.actor, "CN_RETAIL_SALES", [record])

        def refresh(at):
            return refresh_events(self.conn, "CN_RETAIL_SALES", self.pool["pool"], FixedClock(at))

        send("2025-01-31", "2025-02-10T08:00:00Z", "100")
        send("2025-02-28", "2025-03-10T08:00:00Z", "90")
        send("2025-02-28", "2025-03-11T08:00:00Z", "80", 1, "unverified")
        send("2025-03-31", "2025-04-10T08:00:00Z", "75")
        self.assertEqual(2, len(refresh(datetime(2025, 3, 12, tzinfo=UTC))))
        self.assertEqual(1, len(refresh(datetime(2025, 4, 12, tzinfo=UTC))))
        send("2025-01-31", "2025-04-20T08:00:00Z", "105", 1)
        self.assertEqual(1, len(refresh(self.clock.now())))
        self.assertEqual([], refresh(self.clock.now()))
        rows = reviews(self.conn, self.clock.now().isoformat())
        self.assertEqual(8, len(rows))
        changes = [f for row in rows for f in row["evidence"]["changes"]]
        self.assertEqual([("100", "90")] * 2, [(f["previous"], f["current"]) for f in changes])

    def test_review_freezes_card_even_if_pool_member_disappears(self):
        self.import_pool()
        collect(self.conn, self.event, self.clock)
        removed = next(row for row in self.pool["members"] if row.get("watch_metric") == "volume")
        self.pool["members"].remove(removed)
        self.pool["version"] = 2
        doc, receipt = preview(json.dumps(self.pool))
        later = self.clock.now() + timedelta(seconds=1)
        save(self.conn, doc, receipt, later)
        self.assertEqual(1, len(queue(self.conn, later)))
        target = next(
            row for row in reviews(self.conn, later.isoformat()) if row["card"]["name"] == removed["name"]
        )
        self.assertEqual((self.receipt, 1), (target["card"]["receipt"], target["card"]["version"]))
        self.assertTrue(target["evidence"]["hypothesis_hits"])
        self.assertEqual("duplicate", collect(self.conn, self.event, FixedClock(later))["status"])

    def test_retrospective_snapshot_cannot_reveal_quantity(self):
        self.seed_verified_snapshot()
        self.import_pool()
        with self.conn:
            self.conn.execute("UPDATE import_batches SET imported_at='2026-01-04T08:00:00Z'")
        report = holding_research(self.conn, "a1", self.doc)
        self.assertIn("snapshot_not_known_at_cutoff", report["holdings_reasons"])
        self.assertTrue(all(r["holding"] is None and r["role"] == "unknown" for r in report["comparisons"]))
        self.assertEqual([], report["uncovered_holdings"])

    def test_collect_and_decide_rollback_on_audit_failure(self):
        self.import_pool()
        with (
            patch.object(audit, "record", side_effect=RuntimeError("audit failed")),
            self.assertRaises(RuntimeError),
        ):
            collect(self.conn, self.event, self.clock)
        self.assertEqual([], reviews(self.conn, self.clock.now().isoformat()))
        self.assertEqual(2, collect(self.conn, self.event, self.clock)["created"])
        item = reviews(self.conn, self.clock.now().isoformat())[0]
        with (
            patch.object(audit, "record", side_effect=RuntimeError("audit failed")),
            self.assertRaises(RuntimeError),
        ):
            decide(self.conn, item["id"], "acknowledged", "fixture", self.clock)
        self.assertEqual("pending", reviews(self.conn, self.clock.now().isoformat())[0]["outcome"])
