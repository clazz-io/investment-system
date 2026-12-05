from datetime import datetime, timezone
import tempfile
from pathlib import Path
import unittest

from investment_ledger.app.commands.grid import register_filing
from investment_ledger.app.ports import FixedClock
from investment_ledger.app.queries.industries import grid_report
from investment_ledger.db import connect, initialize
from investment_ledger.grid import filing_key, quality
from investment_ledger.ids import sha256_bytes
from investment_ledger.research_sources import parse_release


class GridResearchTests(unittest.TestCase):
    def test_rising_orders_falling_margin_and_cash(self):
        def pair(current, comparable):
            return dict(current=current, comparable=comparable, basis="prior_year_same_period")

        result = quality(
            dict(
                orders=pair("130", "100"),
                revenue=pair("110", "100"),
                cost_of_sales=pair("88", "70"),
                operating_cashflow=pair("-2", "12"),
            )
        )
        self.assertEqual("mixed", result["direction"])
        self.assertEqual("-10.0000", result["change"]["gross_margin_pp"])
        self.assertEqual("-14", result["change"]["operating_cashflow"])
        self.assertEqual("insufficient_evidence", quality(dict(orders=pair("130", "100")))["direction"])

    def test_price_requires_uniform_items_and_batch_totals_are_separate(self):
        from investment_ledger.grid import lot_summary

        a = dict(kind="procurement", symbol="999999.SH", stage="award", batch="A", amount="200")
        b = dict(a, quantity="2", quantity_unit="台", uniform_specification="S1")
        c = dict(a, stage="contract", amount=None, quantity="3")
        totals = lot_summary([a, b, c])
        self.assertIsNone(a["unit_price_cny"])
        self.assertEqual("100", b["unit_price_cny"])
        self.assertEqual("400", totals[0]["disclosed_amount_cny"])
        self.assertIsNone(totals[1]["disclosed_amount_cny"])

    def test_lot_correction_and_cutoff(self):
        raw = b"%PDF-synthetic document for unit test"
        card = dict(
            kind="procurement",
            symbol="999999.SH",
            period_end="2025-03-20",
            currency="CNY",
            stage="award",
            batch="synthetic batch",
            lot="1",
            category="meter",
            awardee_scope="synthetic subsidiary",
            amount="10000",
            locator="p1",
            source_url="https://static.cninfo.com.cn/finalpage/2025-03-20/0000.PDF",
            raw_sha256=sha256_bytes(raw),
        )
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "test.sqlite3")
            self.addCleanup(conn.close)
            initialize(conn)
            clock = FixedClock(datetime(2025, 3, 21, tzinfo=timezone.utc))
            with self.assertRaisesRegex(ValueError, "cited original"):
                register_filing(conn, clock, card, b"%PDF-other", 0, True)
            self.assertEqual(1, register_filing(conn, clock, card, raw, 0, True)["inserted"])
            self.assertEqual(0, register_filing(conn, clock, card, raw, 0, True)["inserted"])
            corrected = dict(card, amount="9000")
            with self.assertRaisesRegex(ValueError, "conflict"):
                register_filing(conn, clock, corrected, raw, 0, True)
            later = FixedClock(datetime(2025, 3, 22, tzinfo=timezone.utc))
            register_filing(conn, later, corrected, raw, 1, True)
            self.assertEqual([], grid_report(conn, "2025-03-20")["filings"])
            self.assertEqual("10000", grid_report(conn, "2025-03-21")["filings"][0]["amount"])
            self.assertEqual(["9000"], [c["amount"] for c in grid_report(conn, "2025-03-22")["filings"]])
            self.assertNotEqual(filing_key(card), filing_key(dict(card, stage="delivery")))

    def test_wits_missing_quantity_and_thousand_dollar_conversion(self):
        head = [
            "Reporter",
            "Trade Flow",
            "Product Code",
            "Product Description",
            "Year",
            "Partner",
            "Trade Value 1000 USD",
            "Quantity",
            "Quantity Unit",
        ]
        row = ["China", "Export", "850421", "Liquid dielectric", "2024", "World", "1,200.50", "", ""]
        html = (
            "<table>"
            + "".join("<tr>" + "".join("<td>" + v + "</td>" for v in r) + "</tr>" for r in (head, row))
            + "</table>"
        )
        url = "https://wits.worldbank.org/trade/comtrade/en/country/CHN/year/2024/tradeflow/Exports/partner/ALL/product/850421"
        data = parse_release("CN_WITS_HS850421_EXPORT", url, html.encode())
        self.assertEqual("1200500.00", data["value"])
        self.assertIsNone(data["quantity"])
        with self.assertRaises(ValueError):
            parse_release("CN_WITS_HS850421_EXPORT", url, html.replace("World", "Japan").encode())


class OfficialTableTests(unittest.TestCase):
    def table(self, rows):
        return (
            "<table>"
            + "".join("<tr>" + "".join("<td>" + v + "</td>" for v in r) + "</tr>" for r in rows)
            + "</table>"
        )

    def test_inventory_selects_aluminum_current_subtotal_not_warrants(self):
        date_table = self.table([["2026-03-06 周报"]])
        cols = [
            ["地区", "仓库", "上周库存", "本周库存", "库存增减", "可用库容量"],
            ["小计", "期货", "小计", "期货", "小计", "期货", "上周", "本周", "增减"],
        ]
        table = self.table(
            cols
            + [["铝", "单位：吨"], ["总计", "120", "90", "110", "80", "-10", "-10", "150", "160", "10"]]
        )
        other = self.table(
            cols
            + [["氧化铝", "单位：吨"], ["总计", "400", "90", "400", "80", "0", "-10", "150", "160", "10"]]
        )
        url = "https://www.shfe.com.cn/data/tradedata/future/stockdata/weeklystock_20260306/ZH/all.html"
        fact = parse_release("CN_SHFE_AL_STOCK", url, (date_table + other + table).encode())
        self.assertEqual("110", fact["value"])
        self.assertIsNone(fact["published_at"])
        with self.assertRaises(ValueError):
            parse_release("CN_SHFE_AL_STOCK", url, (date_table + other).encode())

    def test_nea_ytd_and_regional_monthly_cost(self):
        meta = '<meta name="PubDate" content="2026-06-10 12:00"><meta name="ArticleTitle" content="{}">'
        grid = meta.format("国家能源局发布2026年1-5月份全国电力统计数据") + self.table(
            [["指标名称", "单位", "1-5月累计", "同比增长"], ["电网工程投资完成", "亿元", "100", "9.7"]]
        )
        url = "https://www.nea.gov.cn/20260610/" + "a" * 32 + "/c.html"
        fact = parse_release("CN_NEA_GRID_YTD", url, grid.encode())
        self.assertEqual(
            ("2026-01-01", "2026-05-31", "100"), (fact["period_start"], fact["period_end"], fact["value"])
        )
        with self.assertRaises(ValueError):
            parse_release("CN_NEA_GRID_YTD", url, grid.replace("累计", "计划").encode())
        cost = meta.format("重点工业产品价格旬报（6月上旬）") + self.table(
            [
                ["产品名称", "价格（含税）"],
                ["单位", "当旬（月）均价"],
                ["氧化铝", "元/吨", "1234", "0", "0", "0", "此价格为月均价"],
            ]
        )
        url = "https://www.jyg.gov.cn/gxj/ztzl/gyyxyfz/art/2026/art_" + "a" * 32 + ".html"
        self.assertEqual("1234", parse_release("CN_JYG_ALUMINA_BULLETIN", url, cost.encode())["value"])
        with self.assertRaises(ValueError):
            parse_release("CN_JYG_ALUMINA_BULLETIN", url, cost.replace("月均价", "旬均价").encode())

    def test_reviewed_nea_image_binds_to_release_and_numeric_header(self):
        from investment_ledger.ids import sha256_bytes

        image = b"\x89PNG\r\n\x1a\nsynthetic"
        url = "https://www.nea.gov.cn/20261010/" + "a" * 32 + "/c.html"
        html = (
            '<meta name="PubDate" content="2026-10-10 12:00"><meta name="ArticleTitle" '
            'content="国家能源局发布2026年1-9月份全国电力统计数据"><img src="table.png">'
        ).encode()
        with self.assertRaises(ValueError):
            parse_release("CN_NEA_GRID_YTD", url, html)
        fact = parse_release("CN_NEA_GRID_YTD", url, html, reviewed_table=("table.png", image, "350"))
        self.assertEqual("2026-09-30", fact["period_end"])
        self.assertEqual(sha256_bytes(image), fact["image_sha256"])
        with self.assertRaisesRegex(ValueError, "not linked"):
            parse_release("CN_NEA_GRID_YTD", url, html, reviewed_table=("other.png", image, "350"))
