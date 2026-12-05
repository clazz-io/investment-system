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
