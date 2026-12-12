import unittest
from decimal import Decimal as D

from investment_ledger.valuation_records import bridge, case, fcfe, pe


class Formula(unittest.TestCase):
    def test_financing_cash_only(self):
        self.assertEqual(fcfe(D(100), D(50), D(20), D(0), D(0), "operating", D(5)), 70)
        self.assertEqual(fcfe(D(105), D(50), D(20), D(0), D(0), "financing", D(5)), 70)
        self.assertEqual(fcfe(D(100), D(50), D(0), D(0), D(0), "operating", None), 50)
        self.assertIsNone(fcfe(D(100), D(50), None, D(0), D(0), "operating", None))

    def test_share_basis(self):
        self.assertEqual(pe(D(20), 200, 200, 3000), (20, 15))
        self.assertEqual(pe(D(10), 200, 200, 3000), (10, 15))
        self.assertEqual(pe(D(10), 200, 100, None), (5, None))
        self.assertEqual(pe(D(10), 0, 100, None), (None, None))

    def test_perpetuity(self):
        x = dict(fcff=["10"] * 3, wacc="0.1", g="0", rationale="steady")
        result = case(x, 0, D(10), D(8), D(1))
        self.assertEqual(D(result["operating_ev"]), 100)
        self.assertEqual(D(result["fair_price"]), 10)
        self.assertEqual(D(result["margin"]), D(".2"))
        self.assertEqual(D(result["upside"]), D(".25"))
        self.assertEqual(len(result["sensitivity"]), 4)
        self.assertIsNone(case(x, -200, D(10), D(8), D(1))["fair_price"])
        self.assertIsNotNone(case(dict(x, fcff=["10", "-1", "10"]), 0, D(10), D(8), D(1))["fair_price"])
        for bad in [dict(g=".1"), dict(g="0.1"), dict(fcff=["10", "10", "0"]), dict(wacc=True)]:
            with self.assertRaises(ValueError):
                case(dict(x, **bad), 0, D(10), D(8), D(1))

    def test_bridge(self):
        values = dict(non_operating_assets="0", debt="0", minority="20", other_senior_claims="0")
        items = [
            dict(
                claim_or_asset_id=k,
                value_basis="book_proxy",
                amount=v,
                currency="CNY",
                measurement_date="2026-01-01",
                scope="consolidated",
                included_in_fcff=False,
                approved=True,
                sensitivity="limited",
                rationale="fixture",
                direction="add" if k == "non_operating_assets" else "subtract",
            )
            for k, v in values.items()
        ]
        self.assertEqual(200 + bridge(items, values, "CNY", "2026-01-01"), 180)
        items[2].update(value_basis="estimated_economic", amount="80")
        self.assertEqual(200 + bridge(items, values, "CNY", "2026-01-01"), 120)
        for bad in [dict(included_in_fcff=True), dict(approved=False), dict(currency="HKD")]:
            with self.assertRaises(ValueError):
                bridge([dict(items[0], **bad), *items[1:]], values, "CNY", "2026-01-01")
