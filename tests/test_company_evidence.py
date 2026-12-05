"""Issuer research receipts keep their mandate, financial period and filing evidence."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from investment_ledger import research_strategy
from investment_ledger.app.commands import evidence
from investment_ledger.app.commands.evidence import RecordEvidenceCommand, record_evidence
from investment_ledger.app.commands.grid import register_filing
from investment_ledger.app.errors import AppError
from investment_ledger.app.ports import Actor, FixedClock
from investment_ledger.app.queries import industries
from investment_ledger.db import connect, initialize
from tests.test_company_products import RAW, sample
from tests.test_consumer_research import RAW as OPERATIONS_RAW, filing


YILI = "600887.SH"
FEIHE = "06186.HK"
CUTOFF = "2027-06-01T12:00:00+00:00"
RECORDED = "2027-06-02T12:00:00+00:00"


class CompanyEvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.conn = connect(Path(tmp.name) / "synthetic.sqlite")
        self.addCleanup(self.conn.close)
        initialize(self.conn)
        for symbol in (YILI, FEIHE):
            for year in (2024, 2025):
                self.add_accounts(symbol, year)

    def add_accounts(self, symbol, year, *, revision=0, at=CUTOFF):
        accounts = dict(sample(year), symbol=symbol)
        accounts["products"][0]["volume"] = str(year - 2000 + revision)
        register_filing(self.conn, FixedClock(datetime.fromisoformat(at)), accounts, RAW, revision, True)

    def report(self, symbol, period=None, *, as_of=CUTOFF):
        options = dict(segment="dairy", symbol=symbol)
        if period is not None:
            options["period"] = period
        return industries.consumer_report(self.conn, as_of, **options)

    def record(self, card, at=RECORDED):
        return record_evidence(self.conn, FixedClock(datetime.fromisoformat(at)),
                               RecordEvidenceCommand(**card, actor=Actor("synthetic")))

    def query(self, *, at=RECORDED, **filters):
        return industries.company_evidence_cards(self.conn, at, **filters)

    def test_scoped_card_freezes_symbol_strategy_report_period_and_extracted_values(self):
        for symbol in (YILI, FEIHE):
            with self.subTest(symbol=symbol):
                report = self.report(symbol)
                card = report["evidence_card"]
                self.assertEqual(("symbol", symbol), (card["scope_type"], card["scope_id"]))
                payload = card["payload"]
                self.assertEqual((symbol, "consumer", "dairy", "2025-12-31"),
                                 tuple(payload[key] for key in ("symbol", "industry", "segment", "period_end")))
                self.assertEqual(report["strategies"][0]["rules_hash"], payload["strategy_hash"])
                self.assertEqual(report["company_analysis"], payload["company_analysis"])
                self.assertTrue(payload["company_analysis"]["sources"][0]["receipt"])

    def test_select_period_keeps_only_issuer_current_and_comparative_filings(self):
        for year in (2023, 2024, 2025):
            register_filing(self.conn, FixedClock(datetime.fromisoformat(CUTOFF)), filing(year), OPERATIONS_RAW, 0, True)
        historical = self.report(YILI, "2024-12-31")
        self.assertEqual("2024-12-31", historical["data_cutoff"])
        self.assertEqual({"2023-12-31", "2024-12-31"}, {r["period_end"] for r in historical["filings"]})
        self.assertEqual({"2024-12-31"}, {r["period"] for r in historical["annual_comparisons"]})
        self.assertFalse(historical["company_disclosures"])  # catalogue reference is a 2025 annual report
        self.assertIsNone(self.report(FEIHE, "2023-12-31")["evidence_card"])
        with self.assertRaises(ValueError):
            industries.consumer_report(self.conn, CUTOFF, segment="dairy", period="2025-12-31")

    def test_lookup_requires_matching_issuer_segment_period_and_receipt_time(self):
        ids = {}
        for symbol in (YILI, FEIHE):
            for year in (2024, 2025):
                period = f"{year}-12-31"
                card = self.report(symbol, period)["evidence_card"]
                receipt = self.record(card)
                ids[symbol, period] = receipt.snapshot_id
                retry = self.record(card, at="2027-06-03T12:00:00+00:00")
                self.assertEqual((receipt.snapshot_id, False), (retry.snapshot_id, retry.created))
        # Includes the ambiguous shape written by previous releases. Never infer a company.
        self.record(industries.consumer_report(self.conn, CUTOFF)["evidence_card"])
        self.assertEqual(4, len(set(ids.values())))
        self.assertEqual([], self.query(at="2027-06-02T11:59:59.999999+00:00"))
        self.assertEqual(4, len(self.query(segment="dairy")))
        self.assertEqual(2, len(self.query(period="2024-12-31")))
        self.assertEqual(2, len(self.query(symbol=YILI)))
        for (symbol, period), expected in ids.items():
            rows = self.query(symbol=symbol, segment="dairy", period=period, industry="consumer")
            self.assertEqual([expected], [r["snapshot_id"] for r in rows])
            self.assertEqual(symbol, rows[0]["payload"]["company_analysis"]["symbol"])
            self.assertEqual(RECORDED, rows[0]["recorded_at"])
        self.assertEqual([], self.query(symbol=YILI, segment="infant-formula", period="2024-12-31"))
        self.assertEqual([], self.query(symbol=YILI, industry="grid"))
        self.assertEqual([], self.query(symbol=FEIHE, period="2023-12-31"))

    def test_record_rejects_conflicting_issuer_or_period_inside_the_evidence(self):
        for change in ({"symbol": FEIHE}, {"period_end": "2024-12-31"}):
            with self.subTest(change=change):
                card = self.report(YILI)["evidence_card"]
                card["payload"]["company_analysis"].update(change)
                with self.assertRaises(AppError):
                    self.record(card)
        self.assertEqual(0, self.conn.execute("SELECT count(*) FROM decision_snapshots").fetchone()[0])

    def test_generic_record_verifies_extracted_values_source_receipts_and_snapshot_metadata(self):
        card = self.report(YILI)["evidence_card"]
        other_receipt = self.report(FEIHE)["company_analysis"]["sources"][0]["receipt"]
        mutations = (
            (("payload", "company_analysis", "sources", 0, "receipt"), other_receipt),
            (("payload", "company_analysis", "annual", 0, "reconciled"), "altered"),
            (("payload", "inputs_hash"), "altered"),
            (("verification_status",), "verified"),
            (("as_of_date",), "2001-01-01"),
        )
        for path, value in mutations:
            with self.subTest(path=path):
                altered = deepcopy(card)
                node = altered
                for part in path[:-1]:
                    node = node[part]
                node[path[-1]] = value
                with self.assertRaises(AppError):
                    self.record(altered)
        self.assertFalse(self.query())

    def test_unknown_mandate_invalid_period_and_mismatched_strategy_hash_are_rejected(self):
        for patch_fields in ({"segment": "grid"}, {"industry": "grid"}, {"period_end": "2025-999-99"},
                             {"strategy_hash": "unrelated-mandate"}):
            with self.subTest(fields=patch_fields):
                card = self.report(YILI)["evidence_card"]
                card["payload"].update(patch_fields)
                with self.assertRaises(AppError):
                    self.record(card)
        for invalid in ("invalid", "2025-06-30", "20251231"):
            with self.assertRaises(ValueError):
                self.query(period=invalid)

    def test_multiple_segment_memberships_require_segment_specific_filing_evidence(self):
        edition = deepcopy(research_strategy.edition_at(CUTOFF))
        segments = edition["industries"]["consumer"]["segments"]
        segments["other"] = deepcopy(segments["dairy"])
        with patch.object(research_strategy, "edition_at", return_value=edition), patch.object(
            industries, "edition_at", return_value=edition
        ):
            register_filing(self.conn, FixedClock(datetime.fromisoformat(CUTOFF)), filing(2025), OPERATIONS_RAW, 0, True)
            dairy = self.report(YILI, "2025-12-31")
            self.assertNotIn("company_analysis", dairy)
            self.assertTrue(dairy["evidence_card"]["payload"]["operating_sources"])
            other = industries.consumer_report(self.conn, CUTOFF, segment="other", symbol=YILI, period="2025-12-31")
            self.assertIsNone(other["evidence_card"])
            self.assertFalse(other["filings"])

    def test_first_registration_controls_decision_availability_even_on_retry(self):
        identity = dict(symbol=YILI, segment="dairy", period="2025-12-31", as_of=CUTOFF)
        result = evidence.register_company_evidence(self.conn, FixedClock(datetime.fromisoformat(RECORDED)), **identity)
        retry = evidence.register_company_evidence(
            self.conn, FixedClock(datetime.fromisoformat("2027-06-05T00:00:00+00:00")), **identity
        )
        self.assertEqual((result.snapshot_id, False), (retry.snapshot_id, retry.created))
        card = self.query(**dict(symbol=YILI))[0]
        self.assertEqual(CUTOFF, card["payload"]["analysis_as_of"])
        self.assertEqual(datetime.fromisoformat(RECORDED), datetime.fromisoformat(card["available_at"]))
        self.assertEqual([], self.query(at=CUTOFF, symbol=YILI))
        self.assertEqual(1, self.conn.execute("SELECT COUNT(*) FROM decision_snapshots").fetchone()[0])

    def test_future_revision_preserves_original_card_and_known_at_cutoff(self):
        original = self.report(YILI)["evidence_card"]
        old_id = self.record(original).snapshot_id
        self.add_accounts(YILI, 2025, at="2027-06-04T11:00:00+00:00", revision=1)
        self.assertEqual(original, self.report(YILI)["evidence_card"])
        at = "2027-06-04T13:00:00+00:00"
        updated = self.report(YILI, as_of=at)["evidence_card"]
        new_id = self.record(updated, at).snapshot_id
        self.assertNotEqual(old_id, new_id)
        filters = dict(symbol=YILI, segment="dairy", period="2025-12-31")
        self.assertEqual([old_id], [r["snapshot_id"] for r in self.query(**filters)])
        self.assertEqual({old_id, new_id}, {r["snapshot_id"] for r in self.query(at=at, **filters)})
