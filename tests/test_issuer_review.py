"""Synthetic receipts only. No stored prices, estimates or local research data."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from investment_ledger.app.audit import verify
from investment_ledger.app.commands.grid import register_filing
from investment_ledger.app.ports import FixedClock
from investment_ledger.app.queries.research_board import account_progress, research_board
from investment_ledger.company_products import company_report
from investment_ledger.db import connect, initialize
from investment_ledger.issuer_review import baseline, scenario_value
from tests.test_company_products import RAW, sample
from tests.test_research_board import NOW, review

TOPICS = {"consumer-electronics": {"companies": [{"code": "999999.SH", "group": "精密制造"}]}}


def card(symbol):
    source = sample(2025)
    row = dict(revenue="105", cost="61", operating_cash="-20", capex="8")
    return dict(kind="issuer_baseline", symbol=symbol, current=row, prior=dict(row, revenue="0"),
                basis="synthetic purchases", limits="no product cash flow", **{
                    k: source[k] for k in ("currency", "locator", "source_url", "raw_sha256", "period_end")})


class IssuerTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.conn = connect(Path(tmp.name) / "test.sqlite3")
        self.addCleanup(self.conn.close)
        initialize(self.conn)

    def submit(self, data, revision=0, checked=True, now=NOW):
        return register_filing(self.conn, FixedClock(datetime.fromisoformat(now)), data, RAW, revision, checked)

    def test_baseline_limits_and_revisions(self):
        symbol = "600887.SH"
        source = dict(card(symbol), revenues={"A": "95", "B": "10"})
        self.submit(source)
        self.assertEqual("missing", baseline(self.conn, symbol, "2026-12-12")["status"])
        row = baseline(self.conn, symbol, NOW)
        self.assertEqual("-28", row["current"]["cash_after_capex"])
        self.assertEqual("41.90", row["current"]["gross_margin_pct"])
        self.assertIsNone(row["prior"]["gross_margin_pct"])
        self.assertEqual({"revenue": "0", "cost": None}, row["detail_gaps"])
        self.assertEqual(1, research_board(self.conn, NOW)["baselines"])
        with self.assertRaisesRegex(ValueError, "resolve product"):
            scenario_value(self.conn, symbol, "consumer", NOW, {})
        self.submit(source, 1, False, "2026-12-14T00:00:00Z")
        self.assertEqual("unverified", baseline(self.conn, symbol, "2026-12-14")["status"])
        self.assertEqual("verified", baseline(self.conn, symbol, NOW)["status"])
        self.assertTrue(verify(self.conn).ok)

    def test_published_day_is_not_a_publication_instant(self):
        data = review(published_on="2026-12-10")
        with self.assertRaises(ValueError):
            self.submit(data)
        del data["published_at"]
        with self.assertRaises(ValueError):
            self.submit(dict(data, published_on="2026-12-14"))
        self.submit(data)
        self.assertEqual(1, research_board(self.conn, NOW)["reviewed"])

    def setup_case(self, symbol, industry):
        self.submit(card(symbol))
        self.submit(dict(sample(2025), symbol=symbol))
        product = company_report(self.conn, symbol, NOW)["sources"][0]
        case = dict(rationale="synthetic", invalidation="volume misses", operating_expenses="5",
                    tax_rate="0.2", noncash="3", capex="4",
                    working_capital_increase="-1", normalized_year_two_fcff="10", wacc="0.1", terminal_growth="0")
        if industry == "aluminum":
            case.update(sold_tonnes="5", price_per_tonne="10", cost_per_tonne="5", other_gross="0")
        elif industry == "grid":
            case.update(contracted_orders="200", delivery_fraction="0.5", other_revenue="0", gross_margin="0.25")
        else:
            case.update(units_sold="20", net_unit_price="5", other_revenue="0", gross_margin="0.25")
        return dict(symbol=symbol, industry=industry, receipt=baseline(self.conn, symbol, NOW)["receipt"],
                    product_receipt=product["receipt"], period_end="2025-12-31", currency="CNY", formed_at=NOW,
                    basis="synthetic", cases=dict(downside=dict(case, normalized_year_two_fcff="0"),
                                                  base=case, upside=dict(case, normalized_year_two_fcff="15")))

    def test_enterprise_scenarios_all_industries(self):
        for symbol, industry in (("000807.SZ", "aluminum"), ("601567.SH", "grid"),
                                 ("600887.SH", "consumer"), ("999999.SH", "electronics")):
            with self.subTest(industry=industry):
                payload = self.setup_case(symbol, industry)
                form = scenario_value(self.conn, symbol, industry, NOW, None, topics=TOPICS, template=True)
                self.assertEqual(payload["product_receipt"], form["product_receipt"])
                self.assertIsNone(form["cases"]["base"]["wacc"])
                with self.assertRaises(ValueError):
                    scenario_value(self.conn, symbol, industry, NOW, form, topics=TOPICS)
                cases = scenario_value(self.conn, symbol, industry, NOW, payload, topics=TOPICS)["cases"]
                self.assertIsNone(cases["downside"]["enterprise_value_cny"])
                self.assertEqual("105.45", cases["base"]["enterprise_value_cny"])
                self.assertEqual("150.91", cases["upside"]["enterprise_value_cny"])
        with self.assertRaisesRegex(ValueError, "outside selected"):
            scenario_value(self.conn, symbol, industry, NOW, payload)

    def test_reject_unbound_assumptions_and_unmatched_statements(self):
        symbol = "601567.SH"
        data = self.setup_case(symbol, "grid")
        for invalid in [dict(data, formed_at="2026-12-12T10:00:00Z"), dict(data, product_receipt="wrong"),
                        dict(data, receipt="wrong"), dict(data, cases={})]:
            with self.assertRaises(ValueError):
                scenario_value(self.conn, symbol, "grid", NOW, invalid)
        for key, value in [("delivery_fraction", "1.01"), ("wacc", "0"), ("tax_rate", "NaN")]:
            invalid = dict(data, cases=dict(data["cases"], base={**data["cases"]["base"], key: value}))
            with self.assertRaises(ValueError):
                scenario_value(self.conn, symbol, "grid", NOW, invalid)
        changed = card(symbol)
        changed["current"]["revenue"] = "101"
        self.submit(changed, 1)
        self.assertEqual("mismatch", account_progress(self.conn, symbol, NOW)["status"])
        with self.assertRaisesRegex(ValueError, "resolve product"):
            scenario_value(self.conn, symbol, "grid", NOW, data)
