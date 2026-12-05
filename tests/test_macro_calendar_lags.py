"""Calendar frequency and point-in-time boundaries for economic growth rates."""
from dataclasses import replace
from decimal import Decimal
import unittest
from unittest.mock import patch

from investment_ledger.app.errors import AppError
from investment_ledger.macro_data import ingest_observations
from investment_ledger.macro_features import compute_transform
from investment_ledger.macro_models import load_indicator_registry
from tests import test_macro_features as fixtures


class CalendarLagTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.MacroFeatureFixture()
        self.f.setUp()
        self.addCleanup(self.f.tearDown)

    def add(self, dates, symbol="CN_M2"):
        self.f.add_series(symbol, "percent", dates)

    def calc(self, transform, as_of="2026-03-31", known_at="2026-10-31"):
        return compute_transform(self.f.conn, transform, as_of, known_at)

    def test_missing_adjacent_month_preserves_gap_even_with_an_older_row(self):
        self.add([("2025-01-31", "10"), ("2025-03-31", "12")])
        r = self.calc("mom:CN_M2")
        self.assertEqual(("incomplete", None), (r.status, r.value))
        self.assertIn("2025-02", " ".join(r.missing))
        self.assertEqual(Decimal("20"), Decimal(self.calc("mom:CN_M2:2").value))

    def test_sparse_monthly_yoy_and_qoq_match_calendar_period_despite_date_drift(self):
        self.add([("2024-02-29", "10"), ("2024-11-29", "8"), ("2025-02-28", "12")])
        for operation, value in (("yoy", "20"), ("qoq", "50")):
            with self.subTest(operation=operation):
                r = self.calc(operation + ":CN_M2")
                self.assertEqual("ready", r.status)
                self.assertEqual(Decimal(value), Decimal(r.value))
                self.assertEqual(2, r.sample_size)

    def test_quarterly_observations_compare_quarters(self):
        definition = replace(load_indicator_registry().definitions["CN_M2"],
                             series_id="SYNTH_Q", frequency="Q")
        with patch("investment_ledger.macro_data._definition", return_value=definition):
            self.add([("2024-03-31", "8"), ("2024-12-31", "10"), ("2025-03-31", "12")], "SYNTH_Q")
            for transform, expected in (("qoq:SYNTH_Q", "20"), ("yoy:SYNTH_Q", "50"),
                                        ("yoy:SYNTH_Q:4", "50")):
                with self.subTest(transform=transform):
                    r = self.calc(transform)
                    self.assertEqual("ready", r.status)
                    self.assertEqual(Decimal(expected), Decimal(r.value))
            self.assertIsNone(self.calc("mom:SYNTH_Q").value)
            self.assertIsNone(self.calc("qoq:SYNTH_Q", as_of="2024-12-31").value)

    def test_daily_leap_day_matches_clamped_calendar_date_and_never_a_nearby_quote(self):
        self.add([("2023-02-27", "5"), ("2024-02-29", "12")], "US_10Y")
        self.assertIsNone(self.calc("yoy:US_10Y").value)
        self.add([("2023-02-28", "10")], "US_10Y")
        result = self.calc("yoy:US_10Y")
        self.assertEqual("ready", result.status)
        self.assertEqual(Decimal("20"), Decimal(result.value))

    def test_publication_and_revision_visibility_control_the_exact_base(self):
        self.add([("2025-01-31", "4"), ("2025-03-31", "12")])
        for revision, known, value in ((0, "2025-04-05", "10"), (1, "2025-04-15", "8")):
            row = dict(period_end="2025-02-28", revision=revision, value=value,
                       published_at=known + "T07:00:00Z", known_at=known + "T08:00:00Z",
                       source_record_id="synthetic-" + str(revision), source_name="synthetic",
                       unit="percent", verification_status="verified")
            ingest_observations(self.f.conn, self.f.clock, self.f.actor, "CN_M2", [row])
        for cutoff, expected in (("2025-04-04", None), ("2025-04-05", Decimal("20")),
                                 ("2025-04-15", Decimal("50"))):
            with self.subTest(cutoff=cutoff):
                r = self.calc("mom:CN_M2", as_of="2025-03-31", known_at=cutoff)
                self.assertEqual(expected, Decimal(r.value) if r.value is not None else None)

    def test_ambiguous_period_and_zero_base_do_not_yield_a_growth_rate(self):
        self.add([("2025-01-31", "0"), ("2025-02-10", "8"),
                  ("2025-02-28", "10"), ("2025-03-31", "12")])
        for end in ("2025-02-10", "2025-02-28", "2025-03-31"):
            with self.subTest(end=end):
                r = self.calc("mom:CN_M2", as_of=end)
                self.assertEqual(("incomplete", None), (r.status, r.value))

    def test_nonpositive_lags_are_invalid(self):
        self.add([("2025-01-31", "5"), ("2025-02-28", "10")])
        for lag in ("0", "-1"):
            with self.subTest(lag=lag):
                with self.assertRaises(AppError) as error:
                    self.calc("mom:CN_M2:" + lag)
                self.assertEqual("macro_validation_failed", error.exception.code)

    def test_only_compared_rows_affect_verification_and_missing_values_remain_gaps(self):
        self.add([("2024-12-31", "3"), ("2025-01-31", "10"), ("2025-02-28", "12")])
        def mark(period, status):
            with self.f.conn:
                self.f.conn.execute("UPDATE analysis_observations SET verification_status=? "
                                    "WHERE series_id='CN_M2' AND period_end=?", (status, period))
        mark("2024-12-31", "unverified")
        self.assertEqual("ready", self.calc("mom:CN_M2").status)
        mark("2025-01-31", "unverified")
        self.assertEqual("unverified", self.calc("mom:CN_M2").status)
        mark("2025-01-31", "missing")
        self.assertIsNone(self.calc("mom:CN_M2").value)
