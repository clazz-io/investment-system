"""Two seasonal product lines, a residual business and synthetic consolidated accounts."""

import unittest
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory

from investment_ledger.app.commands.grid import register_filing
from investment_ledger.app.ports import FixedClock
from investment_ledger.company_products import annual
from investment_ledger.db import connect, initialize
from investment_ledger.ids import sha256_bytes
from investment_ledger.integrated_dairy import (
    ASSETS,
    EQUITY,
    FLOW,
    INCOME,
    LIABS,
    PRODUCT_STEPS,
    STEPS,
    check_filing,
    parameters,
    project,
    revenue_bridge,
)
from investment_ledger.valuation import valuation_report

RAW = b"%PDF-synthetic\n%%EOF"
BASE = {
    "symbol": "600887.SH",
    "currency": "CNY",
    "source_url": "https://static.cninfo.com.cn/finalpage/2027-10-31/123.PDF",
    "locator": "synthetic test",
    "raw_sha256": sha256_bytes(RAW),
}
ANN = dict(
    BASE,
    kind="company_accounts",
    period_end="2026-12-31",
    basis="product",
    products=[
        {"product": "A", "revenue": "60", "cost": "30"},
        {"product": "B", "revenue": "40", "cost": "20"},
    ],
    main={"revenue": "100", "cost": "50"},
    other_business={"revenue": "10", "cost": "5"},
    consolidated={"revenue": "110", "cost": "55"},
    undisclosed={"subproduct": ["revenue"]},
)
PRIOR = dict(
    BASE, kind="product_ytd", period_end="2026-09-30", products={"A": "40", "B": "38"}, main_revenue="78"
)
CURRENT = dict(PRIOR, period_end="2027-09-30", products={"A": "45", "B": "40"}, main_revenue="85")
CARD = dict(
    BASE,
    kind="valuation_quarter",
    period_end="2027-09-30",
    prior_ytd_revenue="83",
    shares_outstanding="10",
    total_assets="150",
    balance=dict.fromkeys(ASSETS + LIABS + EQUITY, "0")
    | {"cash": "80", "plant": "60", "deposit_pool": "10", "debt": "10", "parent_equity": "140"},
    income=dict.fromkeys(INCOME, "0")
    | {"revenue": "92", "cost": "50", "pretax": "42", "profit": "42", "parent_profit": "43"},
    cash_flow=dict.fromkeys(FLOW, "0") | {"opening_cash": "70", "cfo": "10", "closing_cash": "80"},
)


class IntegratedDairyTests(unittest.TestCase):
    def setUp(self):
        self.products = revenue_bridge(annual(ANN), CARD, CURRENT, PRIOR)
        self.raw = dict.fromkeys(STEPS, "0") | {
            "wacc": ".1",
            "terminal_roic": ".2",
            "deposit_fraction": ".8",
            "products": {k: dict.fromkeys(PRODUCT_STEPS, "0") | {"margin": ".5"} for k in self.products},
        }

    def test_seasonal_stub_and_perpetuity(self):
        r = project(self.products, CARD, parameters(self.raw, self.products))
        q = r["years"][0]
        self.assertEqual([q["products"][k]["revenue"] for k in ("A", "B", "其他业务")], [20, 2, 5])
        self.assertEqual(q["income"]["revenue"], 27)
        self.assertEqual(q["fcff"], D("13.5"))
        self.assertEqual(r["years"][1]["income"]["revenue"], 119)
        self.assertAlmostEqual(
            r["enterprise_value"], (D("13.5") + D("59.5") / D(".1")) / D("1.1") ** D(".25")
        )
        self.assertEqual(r["parent_equity_value"] - r["enterprise_value"], 78)

    def test_product_bridge_and_interest_classification(self):
        self.raw.update(
            selling_rate=".2",
            rd_rate=".01",
            tax_rate=".2",
            receivables_ratio=".03",
            borrowing_rate=".04",
            deposit_yield=".02",
            da_rate=".02",
            dividend_payout=".4",
        )
        self.raw["products"]["B"].update(capex_rate=".07", inventory_cost_ratio=".15")
        r = project(self.products, CARD, parameters(self.raw, self.products))
        opening = D(CARD["balance"]["cash"])
        for y in r["years"]:
            c, i, b = y["cashflow"], y["income"], y["balance"]
            self.assertAlmostEqual(sum(v["fcff"] for v in y["products"].values()), y["fcff"])
            self.assertAlmostEqual(sum(b[k] for k in ASSETS), sum(b[k] for k in LIABS + EQUITY))
            self.assertAlmostEqual(c["cfi"], i["deposit_income"] - c["capex"])
            self.assertAlmostEqual(c["cff"], -i["interest"] - i["profit"] * D(".4"))
            self.assertAlmostEqual(opening + c["cfo"] + c["cfi"] + c["cff"], b["cash"])
            opening = b["cash"]

    def test_inconsistent_disclosures_and_missing_products(self):
        for invalid in (
            CARD | {"total_assets": "149"},
            CARD | {"shares_outstanding": "2.5"},
            CARD | {"currency": "USD"},
            CARD | {"cash_flow": CARD["cash_flow"] | {"fx": "1"}},
            CARD | {"income": CARD["income"] | {"pretax": "0"}},
            CARD | {"income": CARD["income"] | {"profit": "0"}},
            CURRENT | {"main_revenue": "0"},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                check_filing(invalid)
        for curr, prior in (
            (CURRENT | {"products": {"A": "84"}}, PRIOR),
            (CURRENT | {"products": {"A": "99", "B": "2"}}, PRIOR),
            (CURRENT, PRIOR | {"products": {"A": "30", "B": "41"}}),
        ):
            with self.assertRaises(ValueError):
                revenue_bridge(annual(ANN), CARD, curr, prior)
        for p in (
            self.raw | {"wacc": "0"},
            self.raw | {"products": {}},
            self.raw
            | {"products": self.raw["products"] | {"B": self.raw["products"]["B"] | {"capex_rate": "-1"}}},
        ):
            with self.assertRaises(ValueError):
                parameters(p, self.products)

    def test_cutoff_revisions_and_company_scope(self):
        with TemporaryDirectory() as directory:
            c = connect(Path(directory) / "synthetic.db")
            self.addCleanup(c.close)
            initialize(c)
            clock = FixedClock(datetime(2027, 11, 1, tzinfo=UTC))
            for card in (ANN, CARD, CURRENT, PRIOR | {"symbol": "000001.SZ"}):
                register_filing(c, clock, card, RAW, 0, True)
            inputs = {
                "symbol": BASE["symbol"],
                "anchor": CARD["period_end"],
                "assumed_at": "2027-11-01",
                "scenarios": {k: deepcopy(self.raw) for k in ("bear", "base", "bull")},
            }

            def run(cutoff, args=inputs):
                return valuation_report(c, BASE["symbol"], cutoff, args)

            with self.assertRaisesRegex(ValueError, "missing reviewed"):
                run("2027-11-02")
            register_filing(c, clock, PRIOR, RAW, 0, True)
            r = run("2027-11-02")
            self.assertIsNone(r["undisclosed"]["subproduct"]["revenue"])
            self.assertEqual(r["scenarios"]["base"]["years"][0]["months"], 3)
            self.assertTrue(any(d["driver"] == "margin" and d["product"] == "B" for d in r["sensitivity"]))
            for change in (
                {"symbol": "06186.HK"},
                {"anchor": "2027-06-30"},
                {"assumed_at": "2028-01-01"},
                {"scenarios": {}},
            ):
                with self.assertRaises(ValueError):
                    run("2027-11-02", inputs | change)
            register_filing(c, FixedClock(datetime(2027, 11, 3, tzinfo=UTC)), CURRENT, RAW, 1, False)
            with self.assertRaisesRegex(ValueError, "missing reviewed"):
                run("2027-11-04")
            self.assertEqual(run("2027-11-02"), r)
