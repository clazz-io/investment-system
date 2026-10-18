import csv
import tempfile
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from investment_ledger.db import connect, initialize
from investment_ledger.prices import forward_metrics, import_prices


class PriceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.conn = connect(self.root / "ledger.sqlite3")
        initialize(self.conn)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def price_file(self, future_bars: int) -> Path:
        path = self.root / f"prices-{future_bars}.csv"
        fields = ["symbol", "date", "open", "high", "low", "close", "volume", "source"]
        start = date(2026, 1, 1)
        rows = []
        for offset in range(future_bars + 1):
            close = Decimal("10") + Decimal(offset) / Decimal("10")
            rows.append(
                {
                    "symbol": "000001",
                    "date": (start + timedelta(days=offset)).isoformat(),
                    "open": str(close),
                    "high": str(close + Decimal("0.2")),
                    "low": str(close - Decimal("0.2")),
                    "close": str(close),
                    "volume": "1000",
                    "source": "fixture",
                }
            )
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        return path

    def test_twenty_day_result_requires_twenty_complete_future_bars(self) -> None:
        import_prices(self.conn, self.price_file(19))

        result = forward_metrics(
            self.conn, "000001", "2026-01-01", Decimal("10"), 20
        )

        self.assertEqual("pending", result.status)
        self.assertEqual(19, result.bars_available)
        self.assertIsNone(result.return_pct)
        self.assertIsNone(result.max_drawdown)
        self.assertIsNone(result.max_runup)

    def test_complete_window_produces_return_drawdown_and_runup(self) -> None:
        import_prices(self.conn, self.price_file(20))

        result = forward_metrics(
            self.conn, "000001", "2026-01-01", Decimal("10"), 20
        )

        self.assertEqual("mature", result.status)
        self.assertEqual(20, result.bars_available)
        self.assertEqual(Decimal("0.2"), result.return_pct)
        self.assertEqual(Decimal("-0.02"), result.max_drawdown)
        self.assertEqual(Decimal("0.22"), result.max_runup)

    def test_price_import_is_idempotent(self) -> None:
        path = self.price_file(5)
        self.assertEqual(6, import_prices(self.conn, path))
        self.assertEqual(0, import_prices(self.conn, path))
        self.assertEqual(
            6, self.conn.execute("SELECT COUNT(*) FROM market_prices").fetchone()[0]
        )


if __name__ == "__main__":
    unittest.main()
