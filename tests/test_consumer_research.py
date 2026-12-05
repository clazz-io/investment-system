from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest

from investment_ledger.app.commands.grid import register_filing
from investment_ledger.app.ports import FixedClock
from investment_ledger.app.queries.industries import REPORTS, aluminum_report, consumer_report, grid_report
from investment_ledger.consumer import annual_comparisons
from investment_ledger.db import connect, initialize
from investment_ledger.ids import sha256_bytes
from investment_ledger.research_strategy import INDUSTRIES, edition_at, read_editions, strategy

RAW = b"%PDF-synthetic-public-filing"


def filing(year, sales="20", **extra):
    return dict(
        industry="consumer",
        kind="consumer_operations",
        segment="dairy",
        product="液体乳",
        volume_basis="合成样本同一产品及渠道范围",
        currency="CNY",
        symbol="600887.SH",
        period_end=f"{year}-12-31",
        locator="synthetic table",
        raw_sha256=sha256_bytes(RAW),
        source_url=f"https://static.cninfo.com.cn/finalpage/{year + 1}-04-01/0000.PDF",
        metrics=dict(product_sales_t=sales, **extra),
    )


class ResearchMandateTests(unittest.TestCase):
    def test_sector_segment_company_path(self):
        self.assertEqual(set(INDUSTRIES), set(REPORTS))
        self.assertNotIn("segment", strategy("consumer"))
        self.assertNotIn("target", strategy("consumer", "dairy"))
        path = strategy("consumer", "dairy", "600887.SH")
        self.assertEqual("伊利股份", path["target"]["name"])
        self.assertTrue(path["segment"]["indicators"])
        with self.assertRaisesRegex(ValueError, "before a company"):
            strategy("consumer", symbol="600887.SH")
        for sector, segment, symbol in (("grid", "dairy", None), ("consumer", "dairy", "603556.SH")):
            with self.assertRaises(ValueError):
                strategy(sector, segment, symbol)

    def test_historical_strategy_editions(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            for year in (2024, 2026):
                (p / f"research-strategies-v{year}.json").write_text(
                    json.dumps(dict(effective_at=f"{year}-04-10T00:00:00+00:00", industries={}))
                )
            editions = read_editions(p)
            self.assertIsNone(edition_at("2024-04-09", editions))
            self.assertIs(editions[0], edition_at("2026-04-09", editions))
            self.assertIs(editions[1], edition_at("2026-04-10", editions))

    def test_missing_period_and_invalid_percent_base(self):
        rows = annual_comparisons(
            [
                filing(2020),
                filing(2022, "0", group_operating_cashflow_cny="-5"),
                filing(2023, "12", group_operating_cashflow_cny="8"),
            ]
        )
        by_key = {(r["period"][:4], r["metric"]): r for r in rows}
        self.assertIsNone(by_key["2022", "product_sales_t"]["comparable"])
        self.assertIsNone(by_key["2023", "product_sales_t"]["percent"])
        self.assertEqual("13", by_key["2023", "group_operating_cashflow_cny"]["difference"])
        self.assertIsNone(by_key["2023", "group_operating_cashflow_cny"]["percent"])
        self.assertIsNone(by_key["2022", "unit_revenue"]["current"])

    def test_legacy_grid_filing_for_known_consumer_is_excluded_after_classification(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "synthetic.sqlite3")
            self.addCleanup(conn.close)
            initialize(conn)
            card = dict(
                symbol="600887.SH",
                kind="financial",
                metrics={},
                period_end="2024-12-31",
                verification_status="verified",
            )
            conn.execute(
                "INSERT INTO documents(document_id,kind,document_key,version,content_markdown,"
                "content_sha256,created_at,created_by,subject_type,subject_id) "
                "VALUES('old','grid_filing','old',0,?,?,?,'fixture','company','600887.SH')",
                (json.dumps(card), sha256_bytes(RAW), "2026-01-01T00:00:00+00:00"),
            )
            self.assertEqual(1, len(grid_report(conn, "2026-01-02")["filings"]))
            self.assertEqual([], grid_report(conn, "2027-01-01")["filings"])
            self.assertEqual([], consumer_report(conn, "2027-01-01")["filings"])

    def test_company_isolation_revisions_and_demand_rule(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "synthetic.sqlite3")
            self.addCleanup(conn.close)
            initialize(conn)

            def clock(day):
                return FixedClock(datetime(2027, 6, day, tzinfo=timezone.utc))

            a = filing(2024, "10", product_stock_t="5", product_output_t="12", product_revenue_cny="20")
            b = filing(2025, "9", product_stock_t="4", product_output_t="8", product_revenue_cny="27")
            for bad in (dict(a, industry="grid"), dict(a, symbol="603556.SH"), dict(a, segment="other")):
                with self.assertRaises(ValueError):
                    register_filing(conn, clock(1), bad, RAW, 0, True)
            for c in (a, b):
                self.assertEqual(1, register_filing(conn, clock(1), c, RAW, 0, True)["inserted"])
            self.assertEqual(0, register_filing(conn, clock(1), b, RAW, 0, True)["inserted"])
            r = consumer_report(conn, "2027-06-01", segment="dairy", symbol="600887.SH")
            self.assertEqual(["600887.SH"], [c["symbol"] for c in r["company_disclosures"]])
            self.assertEqual(2, len(r["filings"]))
            self.assertTrue(any("去库与减产" in v for v in r["evidence"].values()))
            self.assertEqual(
                "50.00",
                next(
                    x["percent"]
                    for x in r["annual_comparisons"]
                    if x["metric"] == "unit_revenue" and x["period"] == "2025-12-31"
                ),
            )
            revised = dict(b, metrics=dict(b["metrics"], product_sales_t="11"))
            register_filing(conn, clock(2), revised, RAW, 1, False)
            latest = consumer_report(conn, "2027-06-02")
            self.assertFalse(any(x["period"] == "2025-12-31" for x in latest["annual_comparisons"]))
            historical = consumer_report(conn, "2027-06-01", segment="dairy", symbol="600887.SH")
            self.assertEqual(r["inputs_hash"], historical["inputs_hash"])
            sector = consumer_report(conn, "2027-06-01")
            self.assertIn("06186.HK", {ref["symbol"] for ref in sector["company_disclosures"]})
            self.assertNotEqual(r["inputs_hash"], sector["inputs_hash"])
            self.assertFalse(consumer_report(conn, "2026-01-01")["filings"])
            for other in (grid_report, aluminum_report):
                result = other(conn, "2027-06-02")
                self.assertFalse(result.get("filings"))
                self.assertNotIn("600887.SH", {c["symbol"] for c in result["company_disclosures"]})
