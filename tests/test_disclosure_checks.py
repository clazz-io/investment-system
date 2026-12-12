"""Supplementary annual tables use synthetic figures and never manufacture product costs."""
from datetime import UTC, datetime
from decimal import Decimal
import unittest

from investment_ledger.company_products import annual, check_company_card, performance
from investment_ledger.issuer_review import scenario_template
from tests.test_company_products import RAW, sample


def values(revenue, cost):
    return {"revenue": revenue, "cost": cost}


def group(kind, **fields):
    card = sample(2025)
    del card["main"], card["other_business"]
    card.update(product_scope="consolidated", disclosure=dict(kind=kind, locator="synthetic note", **fields))
    return card


class DisclosureTests(unittest.TestCase):
    def check(self, card):
        check_company_card(card, RAW, datetime(2026, 12, 12, tzinfo=UTC))
        return annual(card)

    def assert_blocked(self, card):
        result = self.check(card)
        self.assertFalse(result["reconciled"])
        with self.assertRaisesRegex(ValueError, "resolve product"):
            scenario_template("electronics", {"status": "verified"},
                              {"status": "unreconciled", "annual": [result]})

    def test_inventory_reversal_is_a_separate_group_adjustment(self):
        card = group("inventory_write_down", amount="-2")
        card["products"].append(dict(product="B", revenue="5", cost="3"))
        result = self.check(card)
        self.assertTrue(result["reconciled"])
        self.assertEqual(Decimal("2"), result["disclosure"]["before_adjustment"]["cost"])
        self.assertEqual(Decimal("3"), result["products"]["B"]["cost"])
        self.assertEqual(Decimal("0"), result["product_gap"]["gross_profit"])
        prior = dict(card, period_end="2024-12-31")
        self.assertEqual("incomparable", performance(card, prior)["status"])
        card["disclosure"]["amount"] = "2"
        self.assert_blocked(card)
        del card["disclosure"]["locator"]
        with self.assertRaises(ValueError):
            self.check(card)

    def test_only_native_table_matches(self):
        card = group("rounded_wan", total_wan=values("0.02", "0.01"))
        card.update(products=[dict(product="A", revenue="200", cost="100")], consolidated=values("239.01", "97"))
        self.assert_blocked(card)
        self.assertEqual(Decimal("-39.01"), self.check(card)["product_gap"]["revenue"])
        card["consolidated"]["revenue"] = "250"
        with self.assertRaisesRegex(ValueError, "precision"):
            self.check(card)
        card["consolidated"]["revenue"] = "200"
        card["products"][0]["cost"] = "99"
        with self.assertRaisesRegex(ValueError, "precision"):
            self.check(card)

    def test_lease_revenue_requires_a_matching_independent_total(self):
        card = group("contracts", total=values("100", "60"), lease_revenue="5")
        card["product_scope"] = "contracts"
        self.assert_blocked(card)
        proof = self.check(card)["disclosure"]
        self.assertEqual(Decimal("1"), proof["cost_outside_table"])
        self.assertIsNone(proof["lease_cost"])
        card["disclosure"]["lease_revenue"] = "4.99"
        with self.assertRaises(ValueError):
            self.check(card)
        card["disclosure"]["lease_revenue"] = "5"
        card["disclosure"]["total"]["cost"] = "61"
        with self.assertRaises(ValueError):
            self.check(card)
        del card["disclosure"]
        with self.assertRaises(ValueError):
            self.check(card)

    def test_missing_cost_is_not_zero_even_when_both_totals_balance(self):
        card = sample(2025)
        card["products"][0]["revenue"] = "95"
        card["disclosure"] = dict(kind="unpaired", product="B", revenue="5", locator="synthetic tables",
                                  regions={"local": values("70", "40"), "export": values("30", "20")})
        self.assert_blocked(card)
        result = self.check(card)
        self.assertIsNone(result["disclosure"]["cost"])
        self.assertNotIn("B", result["products"])
        card["disclosure"]["regions"]["local"]["cost"] = "41"
        with self.assertRaises(ValueError):
            self.check(card)
        card["disclosure"]["regions"]["local"]["cost"] = "40"
        card["disclosure"]["cost"] = "0"
        with self.assertRaises(ValueError):
            self.check(card)
