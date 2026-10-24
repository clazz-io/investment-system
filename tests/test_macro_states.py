from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from investment_ledger.app.ports import Actor, FixedClock
from investment_ledger.db import connect, initialize
from investment_ledger.macro_data import ingest_observations
from investment_ledger.macro_states import (
    evaluate_china_state,
    evaluate_global_rates_state,
    evaluate_market_mechanism,
)


class MacroStateFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = connect(Path(self.tmp.name) / "ledger.sqlite3")
        initialize(self.conn)
        self.clock = FixedClock(datetime(2026, 11, 30, tzinfo=timezone.utc))
        self.actor = Actor("state-tester")

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def add_series(self, series_id: str, unit: str, previous: str, current: str) -> None:
        rows = []
        for period_end, value, suffix in (
            ("2026-10-20", previous, "prev"),
            ("2026-10-21", current, "current"),
        ):
            rows.append({
                "period_end": period_end,
                "revision": 0,
                "value": value,
                "published_at": f"{period_end}T08:00:00+00:00",
                "known_at": f"{period_end}T09:00:00+00:00",
                "source_record_id": f"{series_id}-{suffix}",
                "source_name": "synthetic",
                "unit": unit,
                "verification_status": "verified",
            })
        ingest_observations(self.conn, self.clock, self.actor, series_id, rows)

    def seed_china(self, growth: str, inflation: str, liquidity: str, credit: str) -> None:
        self.add_series("CN_PMI_MANUFACTURING", "index", "49", growth)
        self.add_series("CN_CPI_HEADLINE", "percent", "1.0", inflation)
        self.add_series("CN_M2", "percent", "8.0", liquidity)
        self.add_series("CN_CREDIT_IMPULSE", "percent", "0.0", credit)

    def seed_global(self, *, real_previous: str = "1", real_current: str = "2") -> None:
        self.add_series("US_FED_FUNDS", "percent", "2.0", "2.5")
        self.add_series("US_10Y", "percent", "3.0", "4.0")
        self.add_series("US_2Y", "percent", "2.8", "3.4")
        self.add_series("US_10Y_REAL_YIELD", "percent", real_previous, real_current)
        self.add_series("US_DXY", "index", "100", "102")
        self.add_series("US_HY_OAS", "bp", "300", "350")

    def test_china_state_machine_separates_regimes(self) -> None:
        self.seed_china("51", "1.0", "9.0", "1.0")
        recovery = evaluate_china_state(self.conn, "2026-10-21", "2026-10-22")
        self.assertEqual("recovery", recovery.state)
        self.assertEqual("rising", recovery.axes["growth"])

        self.conn.close()
        self.tmp.cleanup()
        self.setUp()
        self.seed_china("51", "3.0", "9.0", "1.0")
        overheating = evaluate_china_state(self.conn, "2026-10-21", "2026-10-22")
        self.assertEqual("overheating", overheating.state)

    def test_china_stagflation_and_recession_deleveraging(self) -> None:
        self.seed_china("48", "3.0", "8.0", "-1.0")
        stagflation = evaluate_china_state(self.conn, "2026-10-21", "2026-10-22")
        self.assertEqual("stagflation", stagflation.state)

        self.conn.close()
        self.tmp.cleanup()
        self.setUp()
        self.seed_china("48", "0.5", "7.0", "-1.0")
        recession = evaluate_china_state(self.conn, "2026-10-21", "2026-10-22")
        self.assertEqual("recession_deleveraging", recession.state)

    def test_global_state_keeps_nominal_real_curve_dollar_credit_axes(self) -> None:
        self.seed_global()
        result = evaluate_global_rates_state(self.conn, "2026-10-21", "2026-10-22")
        self.assertEqual("rising", result.axes["real_yield"])
        self.assertEqual("rising", result.axes["nominal_10y"])
        self.assertIn(result.axes["curve"], {"bull_steepening", "bear_steepening", "stable"})
        self.assertEqual("rising", result.axes["dollar"])
        self.assertEqual("rising", result.axes["credit_stress"])
        self.assertIn(result.status, {"ready", "unverified"})

    def test_nominal_rising_real_falling_is_distinct_from_both_rising(self) -> None:
        self.seed_global(real_previous="2", real_current="1")
        real_falling = evaluate_global_rates_state(self.conn, "2026-10-21", "2026-10-22")
        self.assertEqual("falling", real_falling.axes["real_yield"])
        self.assertEqual("rising", real_falling.axes["nominal_10y"])
        self.assertNotEqual("tightening_stress", real_falling.state)

    def test_missing_critical_input_blocks_global_state(self) -> None:
        self.seed_global()
        self.conn.execute("DELETE FROM analysis_observations WHERE series_id = 'US_10Y_REAL_YIELD'")
        self.conn.commit()
        result = evaluate_global_rates_state(self.conn, "2026-10-21", "2026-10-22")
        self.assertEqual("incomplete", result.status)
        self.assertIn("real_yield", result.missing)

    def test_market_mechanism_uses_market_specific_inputs(self) -> None:
        self.seed_china("51", "1.0", "9.0", "1.0")
        self.seed_global()
        a_share = evaluate_market_mechanism(self.conn, "A_SHARE", "2026-10-21", "2026-10-22")
        us = evaluate_market_mechanism(self.conn, "US", "2026-10-21", "2026-10-22")
        self.assertIn(a_share.mechanism, {
            "earnings_driven", "rate_valuation_driven", "policy_driven",
            "liquidity_driven", "theme_driven", "crowding_driven", "mixed", "unknown",
        })
        self.assertEqual("rate_valuation_driven", us.mechanism)
        self.assertNotIn("US_DXY", a_share.components.get("required_inputs", ()))
        self.assertIn("US_DXY", us.components.get("required_inputs", ()))


if __name__ == "__main__":
    unittest.main()
