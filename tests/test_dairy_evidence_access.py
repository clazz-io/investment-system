"""Exercise issuer evidence via the CLI and authenticated read-only cockpit."""
from contextlib import redirect_stdout
from datetime import datetime
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from investment_ledger.app.commands.grid import register_filing
from investment_ledger.app.ports import FixedClock
from investment_ledger.cli import main
from investment_ledger.company_products import company_report
from investment_ledger.consumer import annual_comparisons
from investment_ledger.db import connect, initialize
from investment_ledger.research_reports import company_markdown
from tests.test_company_products import RAW, sample
from tests.test_consumer_research import filing
from tests.test_web import WEB_DEPS_AVAILABLE


SYMBOLS = ("600887.SH", "06186.HK")
ANALYSIS = "2027-06-01T12:00:00+00:00"
FREEZE = "2027-06-02T12:00:00+00:00"


class DairyAccessTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "public.sqlite3"
        self.conn = connect(self.db)
        self.addCleanup(self.conn.close)
        initialize(self.conn)
        self.clock = FixedClock(datetime.fromisoformat(FREEZE))
        for symbol in SYMBOLS:
            for year, tons, revenue in ((2024, "395243", "100"), (2025, "473533", "200")):
                card = sample(year)
                card["symbol"] = symbol
                row = card["products"][0]
                row.update(product="synthetic powder", volume=tons, volume_unit="吨", revenue=revenue)
                del row["volume_basis"]
                if year == 2025:
                    row.update(volume_yoy_pct="6.18", revenue_drivers={"volume":"1","price":"1","mix":"1"})
                card["main"]["revenue"] = revenue
                card["consolidated"]["revenue"] = str(int(revenue) + 5)
                register_filing(self.conn, FixedClock(datetime.fromisoformat(ANALYSIS)), card, RAW, 0, True)

    def cli(self, *args):
        out = StringIO()
        with redirect_stdout(out), patch("investment_ledger.research_cli.SystemClock", return_value=self.clock):
            code = main(["research", *args, "--db", str(self.db)])
        self.assertEqual(0, code, out.getvalue())
        return json.loads(out.getvalue())

    def test_cli_scoped_report_freeze_and_lookup(self):
        all_ids = set()
        for symbol in SYMBOLS:
            for year in (2024, 2025):
                period = f"{year}-12-31"
                identity = ["--segment", "dairy", "--symbol", symbol, "--period", period]
                report = self.cli("report", "consumer", *identity, "--as-of", ANALYSIS)
                card = report["evidence_card"]
                self.assertEqual((symbol, period), (card["scope_id"], card["payload"]["period_end"]))
                receipt = self.cli("evidence-freeze", *identity, "--as-of", ANALYSIS)
                self.assertTrue(receipt["created"])
                self.assertFalse(self.cli("evidence-freeze", *identity, "--as-of", ANALYSIS)["created"])
                self.assertEqual([], self.cli("evidence", *identity, "--as-of", ANALYSIS))
                hits = self.cli("evidence", *identity, "--as-of", FREEZE)
                self.assertEqual([receipt["snapshot_id"]], [r["snapshot_id"] for r in hits])
                self.assertEqual((symbol, "dairy", period),
                                 (hits[0]["scope_id"], hits[0]["payload"]["segment"], hits[0]["payload"]["period_end"]))
                all_ids.add(receipt["snapshot_id"])
        self.assertEqual(4, len(all_ids))
        self.assertEqual(2, len(self.cli("evidence", "--segment", "dairy", "--period", "2025-12-31", "--as-of", FREEZE)))
        self.assertFalse(self.cli("evidence", "--symbol", SYMBOLS[1], "--period", "2023-12-31", "--as-of", FREEZE))

    @unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra not installed")
    def test_browser_filters_and_read_only_evidence_lookup(self):
        from fastapi.testclient import TestClient
        from investment_ledger.web.app import create_app

        app = create_app(db_path=self.db, bootstrap_token="fixture", secret_path=self.root / "session")
        with TestClient(app, base_url="http://127.0.0.1:8787") as client:
            endpoint = "/api/v1/research/evidence"
            params = {"segment":"dairy","symbol":SYMBOLS[0],"period":"2024-12-31","as_of":FREEZE}
            self.assertEqual(401, client.get(endpoint, params=params).status_code)
            self.assertEqual(200, client.post("/api/v1/session", json={"token":"fixture"}).status_code)
            receipt = self.cli("evidence-freeze", "--segment", "dairy", "--symbol", SYMBOLS[0],
                               "--period", "2024-12-31", "--as-of", ANALYSIS)
            self.assertEqual([receipt["snapshot_id"]], [r["snapshot_id"] for r in client.get(endpoint, params=params).json()])
            self.assertEqual([], client.get(endpoint, params={**params, "symbol":SYMBOLS[1]}).json())
            self.assertEqual(405, client.post(endpoint, params=params).status_code)
            self.assertEqual(400, client.get(endpoint, params={**params, "period":"invalid"}).status_code)
            company = client.get("/api/v1/research/companies/" + SYMBOLS[0], params=params)
            self.assertEqual("2024-12-31", company.json()["period_end"])

    def test_markdown_distinguishes_raw_reported_comparable_and_residual(self):
        report = company_report(self.conn, SYMBOLS[0], ANALYSIS, "2025-12-31")
        rendered = company_markdown(report)
        self.assertIn("原表算术增幅 19.81%", rendered)
        self.assertIn("公司披露同比 6.18%", rendered)
        self.assertIn("同口径同比 缺失", rendered)
        self.assertIn("未解释残差", rendered)
        self.assertIn("97", rendered)

    def test_consumer_operations_cannot_reintroduce_unscoped_sales_growth(self):
        cards = [filing(2024, "395243", product_revenue_cny="1000000"),
                 filing(2025, "473533", product_revenue_cny="1400000")]
        for card in cards:
            card.pop("volume_basis", None)

        def metric(key):
            return next(r for r in annual_comparisons(cards)
                        if r["period"] == "2025-12-31" and r["metric"] == key)
        self.assertIsNone(metric("product_sales_t")["percent"])
        self.assertIsNone(metric("unit_revenue")["percent"])
        cards[0]["volume_basis"] = cards[1]["volume_basis"] = "same product and channel"
        self.assertEqual("19.81", metric("product_sales_t")["percent"])
        cards[1]["volume_basis"] = "additional outlet"
        self.assertIsNone(metric("product_sales_t")["percent"])

    def test_operations_checks_legacy_unit_and_retains_known_change_from_zero(self):
        cards = [filing(2024, "0"), filing(2025, "12")]
        def sales():
            return next(r for r in annual_comparisons(cards)
                        if r["period"] == "2025-12-31" and r["metric"] == "product_sales_t")
        self.assertEqual("12", sales()["difference"])
        self.assertIsNone(sales()["percent"])
        cards[0]["metrics"]["product_sales_t"] = "10"
        cards[0]["volume_unit"] = "千克"
        self.assertIsNone(sales()["percent"])
        cards[0].pop("volume_unit")
        cards[0].pop("segment")
        self.assertIsNone(sales()["percent"])
