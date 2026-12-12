"""Offline regressions for work planning, review receipts and point-in-time status."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from investment_ledger.app.commands.grid import register_filing
from investment_ledger.app.commands.research import import_release
from investment_ledger.app.audit import verify
from investment_ledger.app.ports import FixedClock
from investment_ledger.app.queries.research_board import research_board
from investment_ledger.app.queries.industries import REPORTS
from investment_ledger.db import connect, initialize
from investment_ledger.ids import sha256_bytes
from investment_ledger.research_strategy import edition_at, strategy
from tests.test_company_products import RAW, sample
from tests.test_research import sample as release_sample, SID, URL

NOW = "2026-12-13T03:30:00+00:00"


def review(**kwargs):
    card = dict(kind="indicator_review", industry="electronics", segment="optics",
                indicator="镜头与模组出货", scope="合成样本·手机镜头", finding="同口径月出货 0 件",
                stance="challenges", period_end="2026-11-30", published_at="2026-12-10T10:00:00+08:00",
                review_due="2027-01-10", source_url="https://example.org/synthetic.pdf",
                locator="合成表一", raw_sha256=sha256_bytes(RAW))
    return dict(card, **kwargs)


class BoardTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.conn = connect(Path(tmp.name) / "test.sqlite3")
        self.addCleanup(self.conn.close)
        initialize(self.conn)

    def submit(self, card, *, now=NOW, revision=0, checked=True):
        return register_filing(self.conn, FixedClock(datetime.fromisoformat(now)), card, RAW, revision, checked)

    def board(self, when=NOW):
        return research_board(self.conn, when)

    def item(self, when=NOW):
        return self.board(when)["industries"]["electronics"]["segments"]["optics"]["checks"][0]

    def test_scope_and_empty_database(self):
        self.assertNotIn("electronics", edition_at("2026-12-11")["industries"])
        before = self.board("2026-12-11")
        self.assertEqual(3, len(before["industries"]))
        self.assertEqual([], before["pipeline"])
        board = self.board()
        self.assertEqual((4, 8, 8, 6), (len(board["industries"]), board["segment_count"],
                                         board["company_count"], len(board["pipeline"])))
        self.assertEqual(0, board["reviewed"])
        self.assertEqual(0, board["reconciled"])
        self.assertEqual("missing", self.item()["status"])
        self.assertEqual(5, len(strategy("electronics", as_of=NOW)["segments"]))
        self.assertFalse(REPORTS["electronics"](self.conn, NOW)["evidence_card"])
        with self.assertRaises(ValueError):
            REPORTS["electronics"](self.conn, "2026-12-11")
        for sector in board["industries"].values():
            self.assertTrue(sector["valuation"])
            self.assertTrue(sector["risk_checks"])
            self.assertTrue(sector["macro"])
            for segment in sector["segments"].values():
                self.assertTrue(segment["checks"])
                self.assertTrue(segment["challenge"])
                for row in segment["checks"]:
                    self.assertTrue(all(row[k] for k in ("indicator", "basis", "frequency", "source")))

    def test_revision_receipts_as_of_and_due_date(self):
        self.assertEqual(1, self.submit(review())["inserted"])
        self.assertEqual(0, self.submit(review())["inserted"])
        self.assertEqual("missing", self.item("2026-12-13T03:29:59Z")["status"])
        self.assertEqual("challenges", self.item()["status"])
        self.assertEqual("stale", self.item("2027-01-11")["status"])
        self.assertEqual(1, self.board()["reviewed"])
        self.assertEqual("challenges", self.board()["tasks"][0]["status"])
        replacement = review(finding="修订样本", stance="supports")
        with self.assertRaisesRegex(ValueError, "conflict"):
            self.submit(replacement)
        self.submit(replacement, now="2026-12-14T01:00:00Z", revision=1, checked=False)
        self.assertEqual("unverified", self.item("2026-12-15")["status"])
        self.assertEqual("challenges", self.item()["status"])
        self.assertEqual(0, self.board("2026-12-15")["reviewed"])
        self.assertEqual(0, self.conn.execute("SELECT count(*) FROM decision_snapshots").fetchone()[0])

    def test_disagreement_and_incomplete_history(self):
        self.submit(review())
        self.submit(review(source_url="https://example.org/b.pdf", stance="supports"))
        self.assertEqual("conflict", self.item()["status"])
        self.assertEqual(2, len(self.item()["receipts"]))
        self.assertEqual(0, self.board()["reviewed"])
        self.assertEqual("conflict", self.board()["tasks"][0]["status"])

    def test_a_different_scope_does_not_replace_a_counterexample(self):
        self.submit(review())
        self.submit(review(scope="合成样本·车载镜头", period_end="2026-12-01", stance="supports"))
        self.assertEqual("mixed_scope", self.item()["status"])
        self.assertEqual(2, len(self.item()["receipts"]))
        self.assertTrue(verify(self.conn).ok)

    def test_rule_change_requires_rechecking_the_same_indicator(self):
        old = review(industry="grid", segment="grid_equipment", indicator="逐包中标与履约")
        self.submit(old, now="2026-12-11T01:00:00Z")
        self.assertEqual("challenges", self.board("2026-12-11")["tasks"][0]["status"])
        self.assertEqual("changed", self.board()["tasks"][0]["status"])
        self.assertEqual(0, self.board()["reviewed"])

    def test_source_health_and_scope_are_independent(self):
        import_release(self.conn, FixedClock(datetime.fromisoformat(NOW)), SID, URL, release_sample(), verified=True)
        sector = self.board()["industries"]["aluminum"]
        self.assertEqual("stale", sector["series"][SID]["status"])
        self.assertEqual(0, sector["verified_series"])
        self.assertEqual(0, self.board()["reviewed"])

    def test_bad_cards_cannot_claim_review(self):
        for change in (dict(industry="grid"), dict(indicator="wrong"), dict(segment="wrong"),
                       dict(published_at="2027-06-01T01:00:00Z"), dict(published_at="2026-12-01"),
                       dict(review_due="2026-11-10"), dict(period_end="2026-12-31"),
                       dict(source_url="javascript:alert(1)"), dict(raw_sha256="x"),
                       dict(stance="buy"), dict(scope=""), dict(rules_hash="forged")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.submit(review(**change))
        self.assertEqual(0, self.board()["reviewed"])

    def test_accounts_are_not_segment_evidence(self):
        self.submit(dict(sample(2025), symbol="000807.SZ"))
        current = self.board()
        self.assertEqual(1, current["reconciled"])
        self.assertEqual(0, current["reviewed"])
        self.assertEqual(0, self.board("2026-12-12")["reconciled"])
        self.assertEqual(0, current["industries"]["aluminum"]["verified_series"])
        self.submit(dict(sample(2024), symbol="000807.SZ", basis="different reporting boundary"))
        sub = self.board()["industries"]["aluminum"]["segments"]["primary_aluminum"]
        self.assertFalse(sub["companies"][0]["comparable"])
