"""Synthetic official table shapes, with all network calls replaced."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from investment_ledger.app.audit import verify
from investment_ledger.app.commands.research import VintageConflict
from investment_ledger.app.ports import FixedClock
from investment_ledger.db import connect, initialize
from investment_ledger.macro_data import series_as_of
from investment_ledger.research_refresh import (
    A00, ALUMINA, FX, NBS, REAL, SAFE, TREASURY, discover, refresh, register_context,
)
from tests.test_research import URL, sample

NOW = "2026-04-06T08:00:00+00:00"
RETAIL = "CN_RETAIL_SALES"


def retail(value="1.2", unit="同比增长(%)"):
    return (f'<meta name="PubDate" content="2026/04/04 10:00">'
            f'<meta name="ArticleTitle" content="2026年1—3月份社会消费品零售总额">'
            f'<table><tr><td>指标</td><td>3月</td><td>1—3月</td></tr>'
            f'<tr><td>金额</td><td>{unit}</td><td>金额</td><td>同比增长(%)</td></tr>'
            f'<tr><td>社会消费品零售总额</td><td>100</td><td>{value}</td>'
            f'<td>400</td><td>90</td></tr></table>').encode()


class RefreshTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.archive = Path(tmp.name) / "originals"
        self.conn = connect(Path(tmp.name) / "test.sqlite3")
        self.addCleanup(self.conn.close)
        initialize(self.conn)
        self.clock = FixedClock(datetime.fromisoformat(NOW))

    def test_monthly_not_ytd_dry_run_and_revisions(self):
        def load(raw, **kwargs):
            return register_context(self.conn, self.clock, RETAIL, URL, raw, **kwargs)
        self.assertEqual("1.2", load(retail(), dry_run=True)["value"])
        self.assertFalse(series_as_of(self.conn, RETAIL, NOW))
        self.assertEqual(1, load(retail())["inserted"])
        self.assertTrue(load(retail())["duplicate"])
        self.assertFalse(series_as_of(self.conn, RETAIL, "2026-04-05"))
        with self.assertRaises(VintageConflict):
            load(retail("2.0"))
        with self.assertRaises(ValueError):
            load(retail(unit="累计同比(%)"))
        self.assertEqual("1.2", series_as_of(self.conn, RETAIL, NOW)[0].value)
        self.assertTrue(verify(self.conn).ok)

    def test_midpoint_scale_and_treasury_ten_year_only(self):
        raw = '<table><tr><td>日期</td><td>美元</td></tr><tr><td>2026-04-03</td><td>700</td></tr></table>'
        row = register_context(self.conn, self.clock, FX, SAFE, raw.encode())
        self.assertEqual(("7", "unverified"), (row["value"], row["verification_status"]))
        feed = b"""<feed><entry><updated>2026-04-03T20:00:00Z</updated><properties>
            <NEW_DATE>2026-04-03T00:00:00</NEW_DATE><TC_5YEAR>10</TC_5YEAR>
            <TC_10YEAR>-0.1</TC_10YEAR></properties></entry></feed>"""
        url = TREASURY + "202604"
        self.assertEqual("-0.1", register_context(self.conn, self.clock, REAL, url, feed)["value"])
        with self.assertRaises(ValueError):
            register_context(self.conn, self.clock, REAL, url, feed.replace(b"04-03", b"04-28"))

    def test_release_discovery_default_deny_and_partial_refresh(self):
        day = self.clock.now().date()
        title = "流通领域重要生产资料市场价格变动情况"
        with self.assertRaises(ValueError):
            discover(A00, day, {NBS: f'<a href="https://example.org/x">{title}</a>'})
        index = f'<a href="./202604/t20260401_123.html">{title}</a>'
        self.assertEqual(URL, discover(A00, day, {NBS: index}))
        with patch("investment_ledger.research_refresh._index", return_value=index.encode()), \
                patch("investment_ledger.research_refresh.fetch", return_value=sample()):
            def run(dry):
                return refresh(self.conn, self.clock, self.archive, series=[RETAIL, ALUMINA, A00],
                               dry_run=dry)["results"]
            self.assertEqual("preview", run(True)[A00]["status"])
            self.assertFalse(self.archive.exists())
            results = run(False)
            self.assertEqual("manual", results[ALUMINA]["status"])
            self.assertEqual("failed", results[RETAIL]["status"])
            self.assertEqual("inserted", results[A00]["status"])
            self.assertEqual("duplicate", run(False)[A00]["status"])
            self.assertEqual(1, len(list(self.archive.iterdir())))
        self.assertTrue(verify(self.conn).ok)
