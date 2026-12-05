"""Synthetic checks for both dairy models and the boundary between DCF and distress valuation."""
import json
import subprocess
import sys
import textwrap
import unittest
from copy import deepcopy
from decimal import Decimal as D

from investment_ledger import integrated_dairy
from investment_ledger.valuation import check_interim, discounted_value, parameters, project, sensitivities
from tests.test_integrated_dairy import ANN, CARD, CURRENT, PRIOR
from tests.test_valuation import PRODUCTS, scenario, snapshot
from investment_ledger.company_products import annual


class DistressValuationTests(unittest.TestCase):
    def test_macro_calculation_cannot_change_an_unrelated_valuation(self):
        # A fresh process exercises import order, including a first macro request in a long-lived cockpit.
        script = textwrap.dedent("""
            from decimal import getcontext
            from tests.test_valuation import PRODUCTS, parameters, project, scenario, snapshot
            def value():
                return project(PRODUCTS, snapshot(), parameters(scenario(), PRODUCTS))["cny_per_share"]
            before = value()
            original_precision = getcontext().prec
            from tests.test_macro_features import MacroFeatureFixture
            from investment_ledger.macro_features import compute_composite
            case = MacroFeatureFixture()
            case.setUp()
            try:
                case.seed_rates()
                compute_composite(case.conn, "GLOBAL_RATES_COMPOSITE", "2026-10-20", "2026-10-21")
            finally:
                case.tearDown()
            assert getcontext().prec == original_precision, (original_precision, getcontext().prec)
            assert value() == before
        """)
        result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_reconciled_high_debt_keeps_signed_bridge_and_withholds_share_price(self):
        card = snapshot()
        card["balance"].update(debt="1020", other_assets="1000")
        card["total_assets"] = "1200"
        check_interim(card)
        base = parameters(scenario(), PRODUCTS)
        case = project(PRODUCTS, card, base)
        self.assertEqual(D("505.34"), case["enterprise_value"].quantize(D(".01")))
        self.assertIsNone(case["cny_per_share"])
        self.assertEqual("distress_valuation_required", case["valuation_status"])
        residual = case["enterprise_value"] + sum(case["equity_bridge"].values())
        self.assertEqual(residual, case["equity_bridge_residual_cny"])
        self.assertEqual(D("-424.66"), residual.quantize(D(".01")))
        self.assertIsNone(case["parent_equity_value"])
        self.assertIsNone(case["terminal_continuation"]["cny_per_share"])
        self.assertEqual("distress_valuation_required", case["terminal_continuation"]["valuation_status"])
        for move in sensitivities(PRODUCTS, card, base, case["cny_per_share"]):
            self.assertIsNone(move["max_abs"])
            self.assertIsNone(move["down"])
            self.assertIsNone(move["up"])
            self.assertIn("base", move["excluded"]["up"])
        self.assertIsNone(json.loads(json.dumps(case, default=str))["cny_per_share"])

    def test_zero_equity_and_independently_distressed_continuation(self):
        assumptions = {"wacc": D(".1"), "terminal_growth": D("0"), "terminal_roic": D(".2")}
        for debt, expected_price in ((D("100"), None), (D("90"), D("1"))):
            with self.subTest(debt=debt):
                case = discounted_value([{"fcff": D("5")}], D(0), D(0), D("10"),
                                        {"debt": -debt}, D("10"), assumptions)
                self.assertEqual(expected_price, case["cny_per_share"])
                if expected_price is None:
                    self.assertEqual(0, case["equity_bridge_residual_cny"])
                continuation = case["terminal_continuation"]
                self.assertIsNone(continuation["cny_per_share"])
                self.assertEqual(50 - debt, continuation["equity_bridge_residual_cny"])

    def test_only_distressed_sensitivity_direction_is_excluded(self):
        card = snapshot()
        card["balance"].update(debt="580", other_assets="560")
        card["total_assets"] = "760"
        check_interim(card)
        base = parameters(scenario(), PRODUCTS)
        value = project(PRODUCTS, card, base)["cny_per_share"]
        wacc = next(move for move in sensitivities(PRODUCTS, card, base, value) if move["driver"] == "wacc")
        self.assertGreater(value, 0)
        self.assertGreater(wacc["down"], 0)
        self.assertIsNone(wacc["up"])
        self.assertIn("distress", wacc["excluded"]["up"])
        self.assertEqual(wacc["down"], wacc["max_abs"])

    def test_nonpositive_enterprise_does_not_yield_a_price_from_cash_alone(self):
        assumptions = {"wacc": D(".1"), "terminal_growth": D("0"), "terminal_roic": D(".2")}
        result = discounted_value([{"fcff": D("10")}], D("-100"), D(0), D("10"),
                                  {"cash": D("20")}, D("10"), assumptions)
        self.assertEqual(0, result["enterprise_value"])
        self.assertEqual(20, result["equity_bridge_residual_cny"])
        self.assertIsNone(result["terminal_ev_fraction"])
        self.assertIsNone(result["cny_per_share"])

    def test_integrated_model_with_debt_uses_the_same_equity_boundary(self):
        card = deepcopy(CARD)
        card["balance"]["debt"] = "1010"
        card["balance"]["other_assets"] = "1000"
        card["total_assets"] = "1150"
        integrated_dairy.check_filing(card)
        products = integrated_dairy.revenue_bridge(annual(ANN), card, CURRENT, PRIOR)
        raw = dict.fromkeys(integrated_dairy.STEPS, "0") | {
            "wacc": ".1", "terminal_roic": ".2", "deposit_fraction": ".8",
            "products": {k: dict.fromkeys(integrated_dairy.PRODUCT_STEPS, "0") | {"margin": ".5"} for k in products},
        }
        case = integrated_dairy.project(products, card, integrated_dairy.parameters(raw, products))
        self.assertGreater(case["enterprise_value"], 0)
        self.assertIsNone(case["cny_per_share"])
        self.assertLess(case["equity_bridge_residual_cny"], 0)
