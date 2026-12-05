from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from investment_ledger.app.ports import Actor, FixedClock
from investment_ledger.db import connect, initialize
from investment_ledger.macro_data import ingest_observations
from investment_ledger.macro_evaluation import replay_state
from investment_ledger.macro_features import (
    compute_composite,
    compute_feature,
    compute_transform,
)


class MacroFeatureFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = connect(Path(self.tmp.name) / "ledger.sqlite3")
        initialize(self.conn)
        self.clock = FixedClock(datetime(2026, 11, 1, tzinfo=timezone.utc))
        self.actor = Actor("feature-tester")

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def add_series(self, series_id: str, unit: str, values: list[tuple[str, str]]) -> None:
        records = []
        for index, (period_end, value) in enumerate(values):
            records.append({
                "period_end": period_end,
                "revision": 0,
                "value": value,
                "published_at": f"{period_end}T08:00:00+00:00",
                "known_at": f"{period_end}T09:00:00+00:00",
                "source_record_id": f"{series_id}-{period_end}-{index}",
                "source_name": "synthetic",
                "unit": unit,
                "verification_status": "verified",
            })
        ingest_observations(
            self.conn, self.clock, self.actor, series_id, records
        )

    def seed_rates(self) -> None:
        self.add_series("US_10Y", "percent", [
            ("2026-10-18", "10.0"),
            ("2026-10-19", "20.0"),
            ("2026-10-20", "30.0"),
        ])
        self.add_series("US_2Y", "percent", [
            ("2026-10-18", "8.0"),
            ("2026-10-19", "10.0"),
            ("2026-10-20", "10.0"),
        ])
        self.add_series("US_10Y_BREAKEVEN", "percent", [
            ("2026-10-20", "4.0"),
        ])

    def test_level_spread_ratio_real_and_directional_transforms(self) -> None:
        self.seed_rates()
        self.assertEqual(
            "30.0",
            compute_transform(self.conn, "level:US_10Y", "2026-10-20", "2026-10-21").value,
        )
        self.assertEqual(
            "20.0",
            compute_transform(self.conn, "spread:US_10Y:US_2Y", "2026-10-20", "2026-10-21").value,
        )
        self.assertEqual(
            "3",
            compute_transform(self.conn, "ratio:US_10Y:US_2Y", "2026-10-20", "2026-10-21").value,
        )
        self.assertEqual(
            "26.0",
            compute_transform(self.conn, "real:US_10Y:US_10Y_BREAKEVEN", "2026-10-20", "2026-10-21").value,
        )

    def test_yoy_mom_qoq_and_rolling_transforms(self) -> None:
        self.add_series("CN_CPI_HEADLINE", "percent", [
            (f"2025-{month:02d}-28", "10.0") for month in range(1, 13)
        ] + [("2026-01-30", "11.0"), ("2026-02-28", "12.0"), ("2026-03-30", "13.0")])
        self.assertEqual(
            "30.0",
            compute_transform(self.conn, "yoy:CN_CPI_HEADLINE:12", "2026-03-30", "2026-04-01").value,
        )
        self.assertEqual(
            "8.333333333333333333333333333333333333300",
            compute_transform(self.conn, "mom:CN_CPI_HEADLINE", "2026-03-30", "2026-04-01").value,
        )
        self.assertEqual(
            "30.0",
            compute_transform(self.conn, "qoq:CN_CPI_HEADLINE", "2026-03-30", "2026-04-01").value,
        )
        z = compute_transform(self.conn, "rolling_z:CN_CPI_HEADLINE:3", "2026-03-30", "2026-04-01")
        self.assertEqual("ready", z.status)
        self.assertTrue(z.value.startswith("1.224744871"))
        percentile = compute_transform(
            self.conn, "rolling_percentile:CN_CPI_HEADLINE:3", "2026-03-30", "2026-04-01"
        )
        self.assertEqual("100", percentile.value)

    def test_diffusion_and_insufficient_sample_are_explicit(self) -> None:
        self.seed_rates()
        diffusion = compute_transform(
            self.conn, "diffusion:US_10Y,US_2Y", "2026-10-20", "2026-10-21"
        )
        self.assertEqual("1", diffusion.value)
        incomplete = compute_transform(
            self.conn, "rolling_z:US_10Y:5", "2026-10-20", "2026-10-21"
        )
        self.assertEqual("incomplete", incomplete.status)
        self.assertIsNone(incomplete.value)

    def test_unverified_input_propagates_to_feature_status(self) -> None:
        self.add_series("US_10Y", "percent", [("2026-10-20", "30.0")])
        result = compute_transform(
            self.conn, "level:US_10Y", "2026-10-20", "2026-10-21"
        )
        self.assertEqual("ready", result.status)
        self.conn.execute(
            "UPDATE analysis_observations SET verification_status = 'unverified' "
            "WHERE series_id = 'US_10Y'"
        )
        self.conn.commit()
        result = compute_transform(
            self.conn, "level:US_10Y", "2026-10-20", "2026-10-21"
        )
        self.assertEqual("unverified", result.status)

    def test_feature_and_composite_persist_status_and_contributions(self) -> None:
        self.seed_rates()
        ready = compute_feature(
            self.conn, "US_10Y_2S10S", "2026-10-20", "2026-10-21"
        )
        self.assertEqual("ready", ready.status)
        self.assertEqual("20.0", ready.value)
        composite = compute_composite(
            self.conn, "GLOBAL_RATES_COMPOSITE", "2026-10-20", "2026-10-21"
        )
        self.assertEqual("ready", composite.status)
        # Spread history is [2, 10, 20]. Population z for 20 = 28 / sqrt(488).
        expected = Decimal(28) / Decimal(488).sqrt()
        self.assertAlmostEqual(expected, Decimal(composite.value), places=24)
        self.assertEqual(Decimal(composite.value), Decimal(composite.contributions["US_10Y_2S10S"]))
        row = self.conn.execute(
            "SELECT status, inputs_hash, missing_json FROM analysis_features "
            "WHERE feature_id = 'US_10Y_2S10S' AND as_of = '2026-10-20'"
        ).fetchone()
        self.assertEqual("ready", row["status"])
        self.assertTrue(row["inputs_hash"])
        self.assertEqual("[]", row["missing_json"])

    def test_late_first_computation_cannot_change_earlier_absence_or_fingerprint(self) -> None:
        self.seed_rates()
        feature = "US_10Y_2S10S"
        early, late = "2026-10-20", "2026-10-21"
        before = replay_state(self.conn, feature, early)
        self.assertEqual(("incomplete", "feature_missing"), (before.status, before.detail["reason"]))
        compute_feature(self.conn, feature, early, late)
        self.assertEqual(before.to_dict(), replay_state(self.conn, feature, early).to_dict())
        self.assertEqual("ready", replay_state(self.conn, feature, late).status)

    def test_later_rerun_preserves_historical_feature_and_idempotent_retry(self) -> None:
        self.seed_rates()
        feature = "US_10Y_2S10S"
        early = "2026-10-20T10:00:00+00:00"
        late = "2026-10-21T10:00:00+00:00"
        day = "2026-10-20"
        original = compute_feature(self.conn, feature, day, early)
        before = replay_state(self.conn, feature, early)
        self.assertEqual(("ready", original.inputs_hash), (before.status, before.inputs_hash))
        later = compute_feature(self.conn, feature, day, late)
        self.assertEqual(before.to_dict(), replay_state(self.conn, feature, early).to_dict())
        compute_feature(self.conn, feature, day, early)
        self.assertEqual(later.inputs_hash, replay_state(self.conn, feature, late).inputs_hash)
        self.assertEqual(2, self.conn.execute(
            "SELECT count(*) FROM analysis_features WHERE feature_id = ?", (feature,)
        ).fetchone()[0])

    def test_composite_vintages_survive_revision_and_out_of_order_retry(self) -> None:
        self.seed_rates()
        key = "GLOBAL_RATES_COMPOSITE"
        day = "2026-10-20"
        early = day + "T10:00:00+00:00"
        late = "2026-10-21T10:00:00+00:00"
        original = compute_composite(self.conn, key, day, early)
        ingest_observations(self.conn, self.clock, self.actor, "US_10Y", [{
            "period_end": day, "revision": 1, "value": "33",
            "published_at": late, "known_at": late, "source_record_id": "revised",
            "source_name": "synthetic", "unit": "percent", "verification_status": "verified",
        }])
        revised = compute_composite(self.conn, key, day, late)
        compute_composite(self.conn, key, day, early)
        rows = self.conn.execute(
            "SELECT known_at, value, inputs_hash FROM analysis_composite_values "
            "WHERE composite_id = ? ORDER BY known_at", (key,)
        ).fetchall()
        self.assertEqual([(early, original.value, original.inputs_hash),
                          (late, revised.value, revised.inputs_hash)], [tuple(row) for row in rows])
        self.assertNotEqual(original.value, revised.value)

    def test_conflicting_inputs_at_same_vintage_cannot_replace_recorded_feature(self) -> None:
        from investment_ledger.app.errors import AppError

        self.seed_rates()
        cutoff = "2026-10-20T12:00:00Z"
        key = "US_10Y_2S10S"
        saved = compute_feature(self.conn, key, "2026-10-20", cutoff)
        retry = compute_feature(self.conn, key, "2026-10-20", "2026-10-20T20:00:00+08:00")
        self.assertEqual(saved, retry)
        self.conn.execute("UPDATE analysis_observations SET value='33' WHERE series_id='US_10Y'")
        self.conn.commit()
        with self.assertRaisesRegex(AppError, "different inputs"):
            compute_feature(self.conn, key, "2026-10-20", cutoff)
        self.assertEqual(saved.inputs_hash, replay_state(self.conn, key, cutoff).inputs_hash)

    def test_composite_missing_policy_is_visible(self) -> None:
        self.seed_rates()
        incomplete = compute_composite(
            self.conn, "GLOBAL_RATES_COMPOSITE_FAIL", "2026-10-20", "2026-10-21"
        )
        self.assertEqual("incomplete", incomplete.status)
        renormalized = compute_composite(
            self.conn, "GLOBAL_RATES_COMPOSITE_RENORM", "2026-10-20", "2026-10-21"
        )
        self.assertEqual("ready", renormalized.status)
        self.assertTrue(renormalized.renormalized_weights)
        self.assertIn("US_HY_OAS_LEVEL", renormalized.missing)


if __name__ == "__main__":
    unittest.main()
