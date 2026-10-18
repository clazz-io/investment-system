import csv
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from investment_ledger.db import connect, initialize
from investment_ledger.event_study import write_event_study
from investment_ledger.importers import import_trades
from investment_ledger.prices import import_prices


class EventStudyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.conn = connect(self.root / "ledger.sqlite3")
        initialize(self.conn)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def test_pending_windows_are_excluded_from_twenty_day_statistics(self) -> None:
        trades = self.root / "trades.csv"
        fields = [
            "dt", "date", "symbol", "name", "biz", "trade_class",
            "成交数量_num", "成交价格_num", "清算金额_num",
            "approx_debt_before", "approx_debt_after", "framework_permission",
        ]
        with trades.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            for offset in (0, 1):
                day = (date(2026, 1, 1) + timedelta(days=offset)).isoformat()
                writer.writerow(
                    {
                        "dt": f"{day} 10:00:00",
                        "date": day,
                        "symbol": "000001",
                        "name": "A",
                        "biz": "融资买入",
                        "trade_class": "成长",
                        "成交数量_num": "10",
                        "成交价格_num": "10",
                        "清算金额_num": "-100",
                        "approx_debt_before": "0",
                        "approx_debt_after": "100",
                        "framework_permission": "P0禁止",
                    }
                )
        import_trades(self.conn, "a1", "legacy", trades)

        prices = self.root / "prices.csv"
        pfields = ["symbol", "date", "open", "high", "low", "close", "source"]
        with prices.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=pfields)
            writer.writeheader()
            for offset in range(21):
                day = (date(2026, 1, 1) + timedelta(days=offset)).isoformat()
                close = 10 + offset / 10
                writer.writerow(
                    {
                        "symbol": "000001",
                        "date": day,
                        "open": close,
                        "high": close,
                        "low": close,
                        "close": close,
                        "source": "fixture_qfq",
                    }
                )
        import_prices(self.conn, prices)

        output = self.root / "event-study"
        write_event_study(
            self.conn,
            account_id="a1",
            date_from="2026-01-01",
            date_to="2026-01-02",
            out_dir=output,
        )

        summary = json.loads(
            (output / "event-study-summary.json").read_text(encoding="utf-8")
        )
        twenty = summary["groups"]["blocked"]["horizons"]["20"]
        self.assertEqual(1, twenty["mature"])
        self.assertEqual(1, twenty["pending"])
        self.assertEqual(1, twenty["return_sample_size"])
        report = (output / "event-study-report.md").read_text(encoding="utf-8")
        self.assertIn("完整20日窗口", report)


if __name__ == "__main__":
    unittest.main()
