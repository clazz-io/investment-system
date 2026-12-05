"""Synthetic accounting, comparability and source-vintage regressions."""

import unittest
from datetime import UTC, datetime, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from investment_ledger.app.commands.grid import register_filing
from investment_ledger.app.ports import FixedClock
from investment_ledger.company_products import (
    annual,
    check_company_card,
    company_report,
    market_evidence,
    performance,
)
from investment_ledger.db import connect, initialize
from investment_ledger.ids import sha256_bytes
from investment_ledger.research_reports import company_markdown

RAW = b"%PDF-fixture\n%%EOF"


def sample(year=2024):
    return dict(
        kind="company_accounts",
        period_end=f"{year}-12-31",
        symbol="999999.SH",
        currency="CNY",
        basis="all group product revenue",
        locator="synthetic tables",
        raw_sha256=sha256_bytes(RAW),
        source_url=f"https://static.cninfo.com.cn/finalpage/{year + 1}-04-01/00.PDF",
        products=[
            dict(
                product="A",
                revenue="100",
                cost="60",
                volume="10",
                volume_unit="件",
                volume_basis="units sold",
            )
        ],
        main=dict(revenue="100", cost="60"),
        other_business=dict(revenue="5", cost="1"),
        consolidated=dict(revenue="105", cost="61"),
    )


def growing():
    c = sample(2025)
    r = c["products"][0]
    r.update(revenue="132", cost="70", volume="12")
    c.update(main=dict(revenue="132", cost="70"), consolidated=dict(revenue="137", cost="71"))
    return c


def obs(metric, subject, value, prior, category="A"):
    return dict(
        metric=metric,
        subject=subject,
        value=value,
        prior_value=prior,
        category=category,
        geography="CN",
        channel="all",
        panel="P",
    )


class ProductTests(unittest.TestCase):
    def test_reconcile_both_levels_and_fail_closed(self):
        c = growing()
        a = annual(c)
        self.assertTrue(a["reconciled"])
        self.assertEqual(Decimal(66), a["consolidated"]["gross_profit"])
        c["main"]["cost"] = "71"
        self.assertEqual(Decimal(-1), annual(c)["product_gap"]["cost"])
        self.assertEqual(Decimal(1), annual(c)["statement_gap"]["cost"])
        self.assertEqual({"status": "unreconciled"}, performance(c, sample()))
        self.assertEqual(
            "incomparable", performance(dict(growing(), basis="parent only"), sample())["status"]
        )

    def test_consolidated_products_and_disclosed_gross_profit(self):
        a, b = growing(), sample()
        for card in (a, b):
            card["product_scope"] = "consolidated"
            card["consolidated"] = card.pop("main")
            del card["other_business"]
            row = card["products"][0]
            row["gross_profit"] = str(Decimal(row["revenue"]) - Decimal(row.pop("cost")))
        self.assertIsNone(annual(a)["statement_gap"])
        self.assertEqual(Decimal(70), annual(a)["products"]["A"]["cost"])
        result = performance(a, b)
        self.assertIsNone(result["main_delta"])
        self.assertIsNone(result["other_business_delta"])
        self.assertEqual(Decimal(32), result["consolidated_revenue_bridge"]["residual"])
        self.assertEqual(Decimal(100), result["products"]["A"]["gross_profit_share_pct"])
        self.assertEqual("incomparable", performance(a, sample())["status"])
        report = {
            "symbol": a["symbol"],
            "as_of": "test",
            "period_end": a["period_end"],
            "annual": [annual(b), annual(a)],
            "comparison": result,
            "notes": [],
            "gaps": [],
            "market": [],
            "sources": [],
        }
        rendered = company_markdown(report)
        self.assertIn("产品合计减合并", rendered)
        self.assertIn("本期合并毛利占比", rendered)
        self.assertNotIn("主营", rendered)
        a["consolidated"]["cost"] = "69"
        self.assertEqual(Decimal(1), annual(a)["product_gap"]["cost"])
        self.assertEqual("unreconciled", performance(a, b)["status"])

    def test_invalid_product_scope_and_inconsistent_gross(self):
        card = sample()
        now = datetime(2026, 6, 1, tzinfo=UTC)
        for scope in ("renamed", "consolidated"):
            with self.assertRaises(ValueError):
                check_company_card(dict(card, product_scope=scope), RAW, now)
        card["products"][0]["gross_profit"] = "39"
        with self.assertRaises(ValueError):
            check_company_card(card, RAW, now)
        card["products"][0]["gross_profit"] = "40"
        for ending in (".pdf", "_c.pdf"):
            card["source_url"] = (
                "https://www1.hkexnews.hk/listedco/listconews/sehk/2025/0428/2025042800100" + ending
            )
            self.assertTrue(check_company_card(card, RAW, now))

    def test_attribution_residual_and_mixed_cost(self):
        c = growing()
        c["products"][0].update(
            revenue_drivers=dict(volume="20", price="7", mix="4"),
            cost_drivers=dict(volume="8", materials_and_mix="1"),
        )
        comp = performance(c, sample())
        p = comp["products"]["A"]
        self.assertEqual(Decimal(1), p["revenue_bridge"]["residual"])
        self.assertEqual(Decimal(1), p["cost_bridge"]["residual"])
        self.assertEqual(Decimal(12), p["gross_profit_bridge"]["effects"]["volume"])
        self.assertEqual(Decimal(0), p["gross_profit_bridge"]["residual"])
        self.assertEqual(Decimal(22), p["delta"]["gross_profit"])
        self.assertEqual(Decimal(1), comp["main_revenue_bridge"]["residual"])
        self.assertNotIn("derived_revenue_bridge", p)

    def test_optional_algebra_and_volume_basis(self):
        c = growing()
        p = performance(c, sample())["products"]["A"]
        self.assertEqual(
            {"volume_at_prior_unit_revenue": Decimal("20"), "price_and_mix_combined": Decimal("12")},
            p["derived_revenue_bridge"],
        )
        self.assertIsNone(p["revenue_bridge"]["effects"]["price"])
        c["products"][0]["volume_yoy_pct"] = "5.00"
        p = performance(c, sample())["products"]["A"]
        self.assertFalse(p["volume"]["consistent"])
        self.assertNotIn("derived_revenue_bridge", p)
        del c["products"][0]["volume_yoy_pct"]
        c["products"][0]["volume_basis"] = "new channel"
        self.assertNotIn("derived_revenue_bridge", performance(c, sample())["products"]["A"])

    def test_powder_table_arithmetic_and_published_growth_remain_separate(self):
        # The volumes and disclosure rate reproduce the two Yili annual tables.
        # Financial amounts in this fixture are synthetic and serve only to exercise the bridge.
        prior, current = sample(), growing()
        for card, sold in ((prior, "395243"), (current, "473533")):
            card["symbol"] = "600887.SH"
            row = card["products"][0]
            row.update(product="奶粉及奶制品", volume=sold, volume_unit="吨")
            del row["volume_basis"]
        current["products"][0]["volume_yoy_pct"] = "6.18"
        product = performance(current, prior)["products"]["奶粉及奶制品"]
        v = product["volume"]
        self.assertEqual((Decimal("19.81"), Decimal("6.18")), (v["raw_table_pct"], v["reported_pct"]))
        self.assertIs(v["raw_matches_reported"], False)
        self.assertIsNone(v["calculated_pct"])
        self.assertIsNone(v["consistent"])
        self.assertIn("scope_unknown", v["reasons"])
        self.assertIn("reported_rate_differs", v["reasons"])
        self.assertNotIn("derived_revenue_bridge", product)

    def test_unit_or_scope_mismatch_cannot_certify_same_arithmetic_rate(self):
        for field, value in (("volume_basis", "new channels"), ("volume_unit", "箱")):
            with self.subTest(field=field):
                c = growing()
                c["products"][0].update({field: value, "volume_yoy_pct": "20"})
                p = performance(c, sample())["products"]["A"]
                self.assertIsNone(p["volume"]["calculated_pct"])
                self.assertIsNone(p["volume"]["consistent"])
                self.assertEqual("incomparable", p["volume"]["status"])
                self.assertEqual("件", p["volume"]["prior_unit"])
                self.assertEqual(Decimal("10"), p["volume"]["prior"])
                self.assertNotIn("derived_revenue_bridge", p)

    def test_volume_zero_missing_and_disclosure_only(self):
        c, b = growing(), sample()
        b["products"][0]["volume"] = "0"
        c["products"][0]["volume_yoy_pct"] = "7.50"
        v = performance(c, b)["products"]["A"]["volume"]
        self.assertIsNone(v["calculated_pct"])
        self.assertIn("zero_base", v["reasons"])
        del c["products"][0]["volume"]
        v = performance(c, b)["products"]["A"]["volume"]
        self.assertIsNone(v["current"])
        self.assertEqual(Decimal("7.50"), v["reported_pct"])

    def test_complete_driver_fields_with_unexplained_change(self):
        c = growing()
        c["products"][0]["revenue_drivers"] = {"volume": "1", "price": "1", "mix": "1"}
        result = performance(c, sample())
        for bridge in (result["products"]["A"]["revenue_bridge"], result["main_revenue_bridge"],
                       result["consolidated_revenue_bridge"]):
            self.assertTrue(bridge["fields_complete"])
            self.assertFalse(bridge["complete"])
            self.assertEqual((Decimal(32), Decimal(3), Decimal(29)),
                             (bridge["change"], bridge["explained"], bridge["residual"]))

    def test_zero_net_residual_does_not_hide_offsetting_unexplained_products(self):
        prior, current = sample(), growing()
        for card, second_amount in ((prior, "40"), (current, "8")):
            card["products"].append(dict(product="B", revenue=second_amount, cost="0"))
            card["main"]["revenue"] = str(Decimal(card["main"]["revenue"]) + Decimal(second_amount))
            card["consolidated"]["revenue"] = str(Decimal(card["main"]["revenue"]) + 5)
        for row in current["products"]:
            row["revenue_drivers"] = {"volume": "0", "price": "0", "mix": "0"}
        result = performance(current, prior)
        scope = result["main_revenue_bridge"]
        self.assertEqual(Decimal(0), scope["residual"])
        self.assertEqual({"A": Decimal(32), "B": Decimal(-32)}, scope["product_residuals"])
        self.assertFalse(scope["complete"])

    def test_new_and_removed_product_rows_reconcile_without_assumed_zero_sales(self):
        prior, current = sample(), growing()
        prior["products"][0]["product"] = "Prior label"
        current["products"][0]["product"] = "Current label"
        current["other_business"]["revenue"] = "3"
        current["consolidated"]["revenue"] = "135"
        result = performance(current, prior)
        scope, group = result["main_revenue_bridge"], result["consolidated_revenue_bridge"]
        self.assertEqual(Decimal(32), scope["residual"])
        self.assertEqual(Decimal(30), group["residual"])
        self.assertEqual(Decimal(-2), group["other_business_residual"])
        self.assertEqual({"Current label": {"presence": "current_only", "scope_contribution": Decimal(132)},
                          "Prior label": {"presence": "prior_only", "scope_contribution": Decimal(-100)}},
                         scope["unmatched_products"])
        self.assertIsNone(result["products"]["Current label"]["delta"])
        self.assertFalse(scope["complete"])

    def test_missing_driver_stays_missing_even_if_the_bridge_adds_up(self):
        c = growing()
        c["products"][0]["revenue_drivers"] = {"volume": "32"}
        bridge = performance(c, sample())["products"]["A"]["revenue_bridge"]
        self.assertEqual(bridge["change"], bridge["explained"])
        self.assertEqual(Decimal(0), bridge["residual"])
        self.assertIsNone(bridge["effects"]["mix"])
        self.assertFalse(bridge["fields_complete"])
        self.assertFalse(bridge["complete"])
        c["products"][0]["revenue_drivers"].update(price="0", mix="0")
        self.assertTrue(performance(c, sample())["main_revenue_bridge"]["complete"])

    def test_market_scopes_and_zero_denominators(self):
        own = obs("own_share_pct", "issuer", "15", "10")
        size = obs("market_retail_cny", "industry", "900", "1000")
        row = market_evidence([own, size])[0]
        self.assertEqual(
            {"market_effect": Decimal("-10"), "share_effect": Decimal("45")}, row["retail_bridge"]
        )
        self.assertEqual(Decimal(35), sum(row["retail_bridge"].values()))
        rows = market_evidence(
            [own, dict(size, channel="online"), obs("peer_share_pct", "peer", "21", "19", "premium")]
        )
        self.assertIsNone(next(r for r in rows if r["subject"] == "issuer")["retail_bridge"])
        self.assertIsNone(market_evidence([dict(own, value="0")])[0]["break_even_market_change_pct"])

    def test_point_in_time_revisions_and_company_isolation(self):
        with TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "s.db")
            self.addCleanup(conn.close)
            initialize(conn)

            def clock(d):
                return FixedClock(datetime(2026, 6, d, tzinfo=timezone.utc))

            a, c = sample(), growing()
            for card in (a, c, dict(c, symbol="999998.SH")):
                register_filing(conn, clock(1), card, RAW, 0, True)
            self.assertEqual(0, register_filing(conn, clock(1), c, RAW, 0, True)["inserted"])
            r = company_report(conn, c["symbol"], "2026-06-01")
            rendered = company_markdown(r)
            self.assertIn("合并营业收入及成本", rendered)
            self.assertIn("收入复算", rendered)
            self.assertNotIn("None", rendered)
            self.assertEqual("comparable", r["comparison"]["status"])
            self.assertEqual(2, len(r["sources"]))
            self.assertIsNone(company_report(conn, "999998.SH", "2026-06-01")["comparison"])
            for bad in (
                dict(c, products=c["products"] * 2),
                dict(c, source_url="https://example.org/foo.pdf"),
            ):
                with self.assertRaises(ValueError):
                    register_filing(conn, clock(2), bad, RAW, 1, True)
            with self.assertRaises(ValueError):
                register_filing(conn, clock(2), c, b"incorrect", 1, True)
            register_filing(conn, clock(2), dict(c, notes=["under review"]), RAW, 1, False)
            self.assertEqual(
                "no_verified_accounts", company_report(conn, c["symbol"], "2026-06-02")["status"]
            )
            self.assertEqual(r, company_report(conn, c["symbol"], "2026-06-01"))
            self.assertEqual([], company_report(conn, c["symbol"], "2026-05-01")["annual"])
