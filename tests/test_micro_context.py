from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from investment_ledger.db import connect, initialize
from investment_ledger.micro_context import (
    classify_price_driver,
    company_macro_context,
    compute_price_implied_context,
    record_instrument_exposure,
)


class MicroContextFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = connect(Path(self.tmp.name) / "ledger.sqlite3")
        initialize(self.conn)
        self.conn.execute(
            "INSERT INTO instruments(symbol, exchange, name) VALUES('600000', 'SSE', 'Fixture')"
        )
        self.conn.commit()

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def evidence(self, keys: tuple[str, ...], status: str = "verified") -> dict[str, dict[str, object]]:
        return {
            key: {"status": status, "as_of": "2026-10-20", "value": "fixture"}
            for key in keys
        }

    def test_technology_context_requires_company_evidence_and_exposes_valuation(self) -> None:
        result = company_macro_context(
            self.conn,
            symbol="600000",
            industry="AI",
            stock_type="growth",
            as_of="2026-10-20",
            company_evidence=self.evidence((
                "company.growth.收入增速",
                "company.growth.利润增速",
                "company.growth.订单可见度",
            )),
            macro_state={"state": "recovery", "status": "ready"},
            market_mechanism="earnings_driven",
        )
        self.assertEqual("technology_growth", result.profile_id)
        self.assertIn("technology_growth", result.valuation_models)
        self.assertEqual("earnings_driven", result.market_driver.driver)
        self.assertEqual("blocked", result.evidence_status.status)
        self.assertTrue(result.evidence_status.missing_keys)
        self.assertIn("customer_and_supply_chain", result.unverified_reasons)

    def test_cyclical_resource_distinguishes_price_volume_and_cost_evidence(self) -> None:
        result = company_macro_context(
            self.conn,
            symbol="600000",
            industry="煤炭",
            stock_type="cycle",
            as_of="2026-10-20",
            company_evidence=self.evidence((
                "company.growth.销量",
                "company.growth.产品价格",
                "company.growth.单位盈利",
                "company.quality.经营现金流",
                "company.quality.自由现金流",
                "company.quality.资产负债率",
                "company.capital_intensity.资本开支",
                "company.capital_intensity.产能利用率",
                "company.capital_intensity.维护性资本开支",
                "company.special_metrics.正常化利润",
                "company.special_metrics.成本曲线位置",
                "company.special_metrics.库存变化",
            )),
            macro_state={"state": "recovery", "status": "ready"},
            market_mechanism="earnings_driven",
        )
        self.assertEqual("cyclical_resources", result.profile_id)
        self.assertEqual("cyclical", result.valuation_models[0])
        self.assertEqual("earnings_driven", result.market_driver.driver)

    def test_trade_exposure_above_twenty_percent_has_independent_cap(self) -> None:
        record_instrument_exposure(
            self.conn,
            symbol="600000",
            exposures={
                "export_share": {"value": "0.25", "unit": "ratio", "confidence": "high"},
                "customer_us_eu_share": {"value": "0.30", "unit": "ratio", "confidence": "medium"},
                "supply_chain_us_eu_share": {"value": "0.10", "unit": "ratio", "confidence": "medium"},
            },
            known_at="2026-10-20T09:00:00+00:00",
            source="company-filing",
            verification_status="verified",
        )
        result = company_macro_context(
            self.conn,
            symbol="600000",
            industry="自动化",
            stock_type="stable_growth",
            as_of="2026-10-20",
            company_evidence={},
            macro_state={"state": "mixed", "status": "unverified"},
        )
        self.assertEqual("red", result.trade_risk.level)
        self.assertEqual("0.05", result.trade_risk.position_cap)
        self.assertIn("export_share_gt_20pct", result.trade_risk.reasons)
        self.assertIn("customer_us_eu_exposure", result.trade_risk.reasons)

    def test_price_driver_and_implied_context_never_authorize_target_price(self) -> None:
        driver = classify_price_driver(
            company_evidence=self.evidence(("company.growth.收入增速",)),
            market_mechanism="rate_valuation_driven",
        )
        self.assertEqual("earnings_driven", driver.driver)
        implied = compute_price_implied_context(
            symbol="600000",
            current_price="100",
            assumptions={"earnings_growth": "0.20", "multiple_range": ["15", "20"]},
            ranges={"bear": "-0.20", "base": "0.10", "bull": "0.30"},
        )
        self.assertEqual("100", implied.current_price)
        self.assertEqual("0.10", implied.ranges["base"])
        self.assertFalse(implied.target_price_authorized)
        self.assertNotIn("target_price", implied.to_dict())

    def test_exposure_input_is_idempotent_and_auditable(self) -> None:
        kwargs = {
            "symbol": "600000",
            "exposures": {"export_share": {"value": "0.10", "unit": "ratio", "confidence": "high"}},
            "known_at": "2026-10-20T09:00:00+00:00",
            "source": "company-filing",
            "verification_status": "verified",
        }
        first = record_instrument_exposure(self.conn, **kwargs)
        second = record_instrument_exposure(self.conn, **kwargs)
        self.assertEqual(1, first.inserted)
        self.assertEqual(1, second.duplicates)
        row = self.conn.execute(
            "SELECT value, source, verification_status FROM analysis_instrument_exposures "
            "WHERE symbol = '600000' AND factor = 'export_share'"
        ).fetchone()
        self.assertEqual("0.10", row["value"])
        self.assertEqual("company-filing", row["source"])


if __name__ == "__main__":
    unittest.main()
