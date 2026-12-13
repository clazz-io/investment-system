"""The optional adapter must not introduce a dependency on the household app or a real book."""

import json
from pathlib import Path
import unittest

from scripts.export_mobile_finance import project


class FinanceReport(unittest.TestCase):
    def setUp(self):
        self.day = "2026-06-30"
        self.assets = {
            "currency": "CNY",
            "as_of": self.day,
            "coverage": "complete",
            "net_asset_minor": 2425000,
            "assets_minor": 2560000,
            "liabilities_minor": 135000,
            "local_net_minor": 1805000,
            "securities_minor": 550000,
            "broker_debt_minor": 40000,
            "broker_cash_minor": 110000,
            "accounts": {"private-account": {"body": "private-snapshot"}},
            "issues": ["private-issue"],
        }
        self.reserve = {
            "currency": "CNY",
            "as_of": self.day,
            "available_minor": 1805000,
            "reserved_minor": 95000,
            "monthly_minor": 371667,
            "burn_minor": 371667,
            "months": "4.86",
            "coverage_issues": [],
        }
        self.period = {
            "as_of": self.day,
            "report": {
                "currency": "CNY",
                "month": "2026-06",
                "status": "closed",
                "coverage": "reconciled",
                "income_minor": 800000,
                "expense_minor": 420000,
                "surplus_minor": 380000,
                "cash_change_minor": 270000,
                "categories_minor": {"食品": 75000, "住房": 250000, "交通": 55000, "医疗": 40000},
                "accounts": {"private": "private-statement"},
            },
            "cash_factors": {
                "_clearing": {"amount_minor": -150000},
                "private-credit": {"amount_minor": 40000, "journals": [99999]},
            },
            "obligations": [
                {"treatment": "reserve", "amount": 95000, "due": "2026-07-05", "account": "private"},
                {"treatment": "monthly", "amount": 0, "id": "private"},
            ],
            "bridge": {
                "month": "2026-06",
                "net_change_minor": 370000,
                "investment_change_ex_flow_minor": -10000,
                "direct_investment_income_minor": 0,
                "opening_equity_minor": 0,
                "revaluation_change_minor": 0,
                "unexplained_minor": 0,
            },
            "history": [
                {
                    "month": "2026-" + month,
                    "expense_minor": amount,
                    "surplus_minor": 800000 - amount,
                    "categories": {"private": 0},
                }
                for month, amount in (("04", 345000), ("05", 350000), ("06", 420000))
            ],
        }

    def project(self):
        return project(
            self.period, self.assets, self.reserve, synthetic=True, liabilities={"private-credit"}
        )

    def test_synthetic_quarter_matches_app_without_account_names_or_journals(self):
        summary = self.project()
        self.assertEqual(
            summary,
            json.loads(
                (Path(__file__).resolve().parents[1] / "ios/Cockpit/Resources/June.json").read_text()
            ),
        )
        self.assertNotIn("private", json.dumps(summary))
        self.assertNotIn("99999", json.dumps(summary))
        self.assertEqual(270000, summary["surplus"] + summary["transferCash"] + summary["debtCash"])
        self.assertEqual(370000, summary["surplus"] + summary["investmentChange"])

    def test_partial_no_fallback_to_covered_assets(self):
        for k in (
            "net_asset_minor",
            "assets_minor",
            "liabilities_minor",
            "securities_minor",
            "broker_cash_minor",
            "broker_debt_minor",
        ):
            self.assets[k] = None
        for k in (
            "net_change_minor",
            "investment_change_ex_flow_minor",
            "revaluation_change_minor",
            "unexplained_minor",
        ):
            self.period["bridge"][k] = None
        self.assets.update(coverage="partial", covered_subtotal_minor=1805000)
        self.reserve.update(coverage_issues=["private-account"], months=None)
        summary = self.project()
        self.assertIsNone(summary["net"])
        self.assertIsNone(summary["months"])
        self.assertEqual(0, summary["investmentIncome"])
        self.assertTrue(summary["safetyGap"])
        self.assertNotIn("private", json.dumps(summary))

    def test_rejects_inconsistent_reports(self):
        for report, key, wrong in (
            (self.assets, "currency", "HKD"),
            (self.reserve, "as_of", "2026-05-31"),
            (self.period["bridge"], "month", "2026-07"),
            (self.period["report"], "cash_change_minor", 0),
        ):
            with self.subTest(key=key):
                previous = report[key]
                report[key] = wrong
                with self.assertRaises(ValueError):
                    self.project()
                report[key] = previous
