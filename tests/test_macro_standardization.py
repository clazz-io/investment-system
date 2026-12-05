"""Weighted macro composites from synthetic, point-in-time source observations."""
import json
import unittest
from decimal import Decimal

from investment_ledger.macro_features import compute_composite
from tests import test_macro_features as fixture


SPREAD = "US_10Y_2S10S"
CREDIT = "US_HY_OAS_LEVEL"
DAY = "2026-10-20"
KNOWN = "2026-10-21"
DAYS = ["2026-10-18", "2026-10-19", DAY]


class StandardizationTests(unittest.TestCase):
    setUp = fixture.MacroFeatureFixture.setUp
    tearDown = fixture.MacroFeatureFixture.tearDown
    add_series = fixture.MacroFeatureFixture.add_series

    def seed(self, credit=(100, 300), dates=("2026-10-19", DAY)):
        self.add_series("US_10Y", "percent", list(zip(DAYS, ("13", "20", "30"))))
        self.add_series("US_2Y", "percent", list(zip(DAYS, ("10", "10", "10"))))
        self.add_series("US_HY_OAS", "bp", [(p, str(v)) for p, v in zip(dates, credit)])

    def composite(self, key="GLOBAL_RATES_COMPOSITE_FAIL", cutoff=KNOWN):
        return compute_composite(self.conn, key, DAY, cutoff)

    def test_joint_sample_uses_verified_dates_and_standardizes_before_weighting(self):
        self.seed()
        result = self.composite()
        self.assertEqual(Decimal(2), Decimal(result.value))
        self.assertEqual({SPREAD: Decimal(1), CREDIT: Decimal(1)},
                         {key: Decimal(v) for key, v in result.contributions.items()})
        self.assertEqual("2", result.version)
        self.assertEqual(DAYS[1:], result.normalization["periods"])
        self.assertEqual(DAY, result.normalization["target_period"])
        stored = json.loads(self.conn.execute("SELECT contribution_json FROM analysis_composite_values").fetchone()[0])
        self.assertEqual(result.normalization, stored["normalization"])
        self.assertEqual(result.contributions, stored["contributions"])
        self.assertEqual("2", stored["version"])

    def test_constant_series_fails_or_renormalizes_only_by_declared_policy(self):
        self.seed(credit=(300, 300))
        strict = self.composite()
        self.assertIsNone(strict.value)
        self.assertIn(CREDIT, strict.missing)
        reduced = self.composite("GLOBAL_RATES_COMPOSITE_RENORM")
        self.assertEqual(["US_HY_OAS_LEVEL"], list(reduced.missing))
        self.assertEqual({SPREAD: "1"}, reduced.renormalized_weights)
        self.assertEqual(DAYS, reduced.normalization["periods"])
        self.assertEqual("zero_variance", reduced.normalization["components"][CREDIT]["reason"])
        self.assertNotEqual(Decimal(20), Decimal(reduced.value))

    def test_no_carry_forward_to_missing_component_or_input_date(self):
        self.seed()
        with self.conn:
            self.conn.execute("DELETE FROM analysis_observations WHERE series_id='US_2Y' AND period_end=?", (DAY,))
        strict = self.composite()
        self.assertIsNone(strict.value)
        self.assertEqual((SPREAD,), strict.missing)
        self.assertEqual("missing_current_period", strict.normalization["components"][SPREAD]["reason"])
        reduced = self.composite("GLOBAL_RATES_COMPOSITE_RENORM")
        self.assertEqual({CREDIT: "1"}, reduced.renormalized_weights)
        self.assertEqual(Decimal(1), Decimal(reduced.value))

    def test_first_observation_unknown_zero_weight_does_not_require_history(self):
        self.seed(credit=(300,), dates=(DAY,))
        single = self.composite()
        self.assertIsNone(single.value)
        self.assertIn(CREDIT, single.missing)
        zero = self.composite("GLOBAL_RATES_COMPOSITE")
        self.assertEqual("ready", zero.status)
        self.assertEqual("zero_weight", zero.normalization["components"]["US_10Y_REAL_YIELD_FEATURE"]["reason"])

    def test_previous_frozen_format_stays_readable_after_new_vintage(self):
        self.seed()
        key = "GLOBAL_RATES_COMPOSITE_FAIL"
        with self.conn:
            self.conn.execute("INSERT INTO analysis_composites VALUES(?, 'old','weighted_zscore',"
                              "'[]','{}','fail','1','active','legacy-definition')", (key,))
            self.conn.execute("INSERT INTO analysis_composite_values VALUES(?, ?, ?, '320', 'ready', ?,"
                              "'[]',NULL,'legacy-inputs')",
                              (key, DAY, "2026-10-21T00:00:00+00:00", json.dumps({SPREAD:"20", CREDIT:"300"})))
        legacy = self.composite(key)
        self.assertEqual(("1", "320", "legacy-inputs"), (legacy.version, legacy.value, legacy.inputs_hash))
        self.assertEqual("2", self.composite(key, "2026-10-22").version)
        self.assertEqual(legacy, self.composite(key))

    def test_only_one_common_date_leaves_both_uncalibrated(self):
        self.seed(credit=(100, 300), dates=("2026-10-17", DAY))
        result = self.composite("GLOBAL_RATES_COMPOSITE_RENORM")
        self.assertIsNone(result.value)
        self.assertEqual({SPREAD, CREDIT}, set(result.missing))
        self.assertEqual([DAY], result.normalization["periods"])
        self.assertIsNone(result.renormalized_weights)

    def test_late_revision_of_history_cannot_change_frozen_early_score(self):
        from investment_ledger.macro_data import ingest_observations

        self.seed(credit=(100, 200, 300), dates=DAYS)
        early = self.composite()
        late = "2026-10-22T12:00:00+00:00"
        ingest_observations(self.conn, self.clock, self.actor, "US_10Y", [{
            "period_end": DAYS[0], "revision": 1, "value": "28", "published_at": late,
            "known_at": late, "source_record_id": "revised-10y", "source_name": "synthetic",
            "unit": "percent", "verification_status": "verified",
        }])
        later = self.composite(cutoff=late)
        self.assertNotEqual(later.value, early.value)
        self.assertNotEqual(later.inputs_hash, early.inputs_hash)
        self.assertEqual(early, self.composite())

    def test_unverified_latest_input_is_distinct_from_missing_date(self):
        self.seed()
        with self.conn:
            self.conn.execute("UPDATE analysis_observations SET verification_status='unverified' "
                              "WHERE period_end=? AND series_id='US_HY_OAS'", (DAY,))
        result = self.composite()
        self.assertIsNone(result.value)
        self.assertEqual("unverified_input", result.normalization["components"][CREDIT]["reason"])
