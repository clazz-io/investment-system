"""Synthetic June valuation. No public issuer amounts or private ledger records."""

import unittest
from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory

from investment_ledger.app.commands.grid import register_filing
from investment_ledger.app.ports import FixedClock
from investment_ledger.db import connect, initialize
from investment_ledger.ids import sha256_bytes
from investment_ledger.research_strategy import strategy
from investment_ledger.valuation import (
    ASSETS,
    CASH_FLOW,
    EQUITY,
    INCOME,
    LIABS,
    STEPS,
    check_interim,
    parameters,
    project,
    sensitivities,
    valuation_report,
)

RAW = b"%PDF-synthetic\n%%EOF"
SYMBOL = "06186.HK"


def snapshot():
    balance = dict.fromkeys(ASSETS + LIABS + EQUITY, "0")
    balance.update(cash="100", fixed_assets="100", debt="20", parent_equity="170", nci="10")
    income = dict.fromkeys(INCOME, "0")
    income.update(revenue="40", cost="20", gross="20", pretax="20", profit="20", parent_profit="18")
    cfs = dict.fromkeys(CASH_FLOW, "0")
    cfs.update(opening_cash="90", closing_cash="100", cfo="10")
    return dict(
        kind="valuation_interim",
        symbol=SYMBOL,
        currency="CNY",
        period_end="2027-06-30",
        income=income,
        balance=balance,
        total_assets="200",
        cash_flow=cfs,
        issued_shares="11",
        treasury_shares="1",
        prior_h1_revenue="35",
        locator="synthetic tables",
        source_url="https://www1.hkexnews.hk/listedco/listconews/sehk/2027/0901/202709010001.pdf",
        raw_sha256=sha256_bytes(RAW),
    )


def scenario():
    return dict.fromkeys(STEPS, "0") | dict(
        wacc=".1",
        terminal_roic=".2",
        nci_multiple="1",
        structured_recovery="1",
        products={"A": {"growth": "0", "margin": ".5"}},
    )


PRODUCTS = {"A": {"revenue": "100", "gross_profit": "50", "cost": "50"}}


class ValuationTests(unittest.TestCase):
    def test_independent_pv_and_cash_balance(self):
        c = snapshot()
        check_interim(c)
        r = project(PRODUCTS, c, parameters(scenario(), PRODUCTS))
        self.assertEqual(r["years"][0]["fcff"], 30)
        self.assertEqual(r["years"][0]["income"]["revenue"], 60)
        self.assertEqual(r["years"][0]["balance"]["cash"], 130)
        self.assertEqual(r["years"][0]["income"]["parent_profit"], 27)
        self.assertTrue(all(abs(y["balance_gap"]) < D("0.000001") for y in r["years"]))
        # At December year end a no-growth perpetual 50 cash flow is worth 500.
        expected = (30 + 500) / D("1.1").sqrt()
        self.assertAlmostEqual(r["enterprise_value"], expected)
        self.assertEqual(r["terminal_continuation"]["cny_per_share"], r["cny_per_share"])
        self.assertAlmostEqual(r["cny_per_share"], (expected + 100 - 20 - 10) / 10)

    def test_opening_reconciliation_and_shares(self):
        for section, field in (
            ("balance", "debt"),
            ("income", "gross"),
            ("income", "pretax"),
            ("cash_flow", "fx"),
            (None, "issued_shares"),
        ):
            with self.subTest(field=field):
                c = snapshot()
                (c[section] if section else c)[field] = "1"
                with self.assertRaises(ValueError):
                    check_interim(c)

    def test_timing_and_invalid_scenarios(self):
        for changes in (
            {"wacc": "0"},
            {"terminal_growth": ".2"},
            {"structured_recovery": "1.1"},
            {"products": {"B": {"growth": "0", "margin": ".5"}}},
        ):
            with self.assertRaises(ValueError):
                parameters(scenario() | changes, PRODUCTS)
        c = snapshot()
        c["income"]["revenue"] = "110"
        with self.assertRaisesRegex(ValueError, "realized interim"):
            project(PRODUCTS, c, parameters(scenario(), PRODUCTS))

    def test_sensitivity_reruns_balance_and_funding(self):
        base = parameters(scenario(), PRODUCTS)
        value = project(PRODUCTS, snapshot(), base)["cny_per_share"]
        rows = sensitivities(PRODUCTS, snapshot(), base, value)
        result = {r["driver"]: r for r in rows}
        self.assertLess(result["wacc"]["up"], 0)
        self.assertLess(result["selling_rate"]["up"], 0)
        self.assertIsNone(result["structured_recovery"]["up"])
        self.assertIn("structured_recovery", result["structured_recovery"]["excluded"]["up"])
        self.assertEqual(result["dividend_payout"]["up"], 0)
        self.assertEqual(base["wacc"], D(".1"))

    def test_catalog_and_evidence_cutoff(self):
        with self.assertRaises(ValueError):
            strategy("consumer", "dairy", SYMBOL, as_of="2026-12-01")
        self.assertEqual(
            strategy("consumer", "dairy", SYMBOL, as_of="2027-11-01")["target"]["valuation_model"],
            "dairy-fcff-v1",
        )
        with TemporaryDirectory() as directory:
            conn = connect(Path(directory) / "research.db")
            self.addCleanup(conn.close)
            initialize(conn)
            clock = FixedClock(datetime(2027, 10, 1, tzinfo=timezone.utc))
            c = snapshot()
            annual = dict(
                c,
                kind="company_accounts",
                period_end="2026-12-31",
                basis="all products",
                product_scope="consolidated",
                products=[{"product": "A", "revenue": "100", "cost": "50"}],
                consolidated={"revenue": "100", "cost": "50"},
            )
            args = dict(
                symbol=SYMBOL,
                anchor=c["period_end"],
                assumed_at="2027-09-01",
                scenarios={k: scenario() for k in ("bear", "base", "bull")},
            )
            register_filing(conn, clock, annual, RAW, 0, True)
            register_filing(conn, clock, c, RAW, 0, True)
            r = valuation_report(conn, SYMBOL, "2027-10-02", args)
            self.assertEqual(r["scenarios"]["base"]["shares_outstanding"], "10")
            with self.assertRaises(ValueError):
                valuation_report(conn, SYMBOL, "2027-09-30", args)
            with self.assertRaises(ValueError):
                valuation_report(conn, SYMBOL, "2027-10-02", args | {"assumed_at": "2027-11-01"})
            register_filing(conn, FixedClock(datetime(2027, 10, 4, tzinfo=timezone.utc)), c, RAW, 1, False)
            with self.assertRaisesRegex(ValueError, "requires review"):
                valuation_report(conn, SYMBOL, "2027-10-05", args)
            self.assertEqual(valuation_report(conn, SYMBOL, "2027-10-02", args), r)
