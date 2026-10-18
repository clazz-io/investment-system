import csv
import tempfile
import unittest
from pathlib import Path

from investment_ledger.db import connect, initialize
from investment_ledger.importers import ImportValidationError, import_trades


class ImporterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.conn = connect(self.root / "ledger.sqlite3")
        initialize(self.conn)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def write_csv(self, name: str, fieldnames: list[str], rows: list[dict]) -> Path:
        path = self.root / name
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
        return path

    def test_imports_legacy_rows_and_is_idempotent(self) -> None:
        fields = [
            "dt",
            "date",
            "symbol",
            "name",
            "biz",
            "trade_class",
            "成交数量_num",
            "成交价格_num",
            "清算金额_num",
            "approx_debt_before",
            "approx_debt_after",
            "framework_permission",
        ]
        path = self.write_csv(
            "legacy.csv",
            fields,
            [
                {
                    "dt": "2026-01-02 09:35:00",
                    "date": "2026-01-02",
                    "symbol": "000001",
                    "name": "平安银行",
                    "biz": "普通买入",
                    "trade_class": "价值",
                    "成交数量_num": "100",
                    "成交价格_num": "10.00",
                    "清算金额_num": "-1001.00",
                    "approx_debt_before": "0",
                    "approx_debt_after": "0",
                    "framework_permission": "允许",
                },
                {
                    "dt": "2026-01-03 10:00:00",
                    "date": "2026-01-03",
                    "symbol": "000001",
                    "name": "平安银行",
                    "biz": "普通卖出",
                    "trade_class": "价值",
                    "成交数量_num": "-100",
                    "成交价格_num": "10.50",
                    "清算金额_num": "1048.50",
                    "approx_debt_before": "0",
                    "approx_debt_after": "0",
                    "framework_permission": "需复核",
                },
            ],
        )

        first = import_trades(self.conn, "gf-credit", "legacy", path)
        second = import_trades(self.conn, "gf-credit", "legacy", path)

        self.assertEqual(2, first.imported_rows)
        self.assertFalse(first.duplicate)
        self.assertEqual(first.batch_id, second.batch_id)
        self.assertTrue(second.duplicate)
        self.assertEqual(2, self.conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0])
        buy = self.conn.execute(
            "SELECT * FROM trades WHERE business_type = 'cash_buy'"
        ).fetchone()
        self.assertEqual("100", buy["quantity"])
        self.assertEqual("1.00", buy["fee"])
        self.assertEqual("允许", buy["framework_permission"])

    def test_imports_gf_chinese_columns_and_normalizes_direction(self) -> None:
        fields = [
            "成交日期",
            "成交时间",
            "证券代码",
            "证券名称",
            "业务名称",
            "成交数量",
            "成交价格",
            "清算金额",
        ]
        path = self.write_csv(
            "gf.csv",
            fields,
            [
                {
                    "成交日期": "2026-01-05",
                    "成交时间": "09:40:01",
                    "证券代码": "600000",
                    "证券名称": "浦发银行",
                    "业务名称": "融资买入",
                    "成交数量": "200",
                    "成交价格": "8.00",
                    "清算金额": "-1601.20",
                },
                {
                    "成交日期": "2026-01-06",
                    "成交时间": "10:01:01",
                    "证券代码": "600000",
                    "证券名称": "浦发银行",
                    "业务名称": "还款卖出",
                    "成交数量": "200",
                    "成交价格": "8.20",
                    "清算金额": "1638.00",
                },
            ],
        )

        result = import_trades(self.conn, "gf-credit", "gf", path)
        rows = self.conn.execute(
            "SELECT business_type, quantity, financing FROM trades ORDER BY traded_at"
        ).fetchall()

        self.assertEqual(2, result.imported_rows)
        self.assertEqual(
            [("financing_buy", "200", 1), ("repayment_sell", "-200", 1)],
            [(row["business_type"], row["quantity"], row["financing"]) for row in rows],
        )

    def test_malformed_file_records_failed_batch_and_rolls_back(self) -> None:
        path = self.write_csv(
            "bad.csv",
            ["成交日期", "证券代码", "业务名称"],
            [{"成交日期": "2026-01-05", "证券代码": "600000", "业务名称": "融资买入"}],
        )

        with self.assertRaises(ImportValidationError):
            import_trades(self.conn, "gf-credit", "gf", path)

        self.assertEqual(0, self.conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0])
        failed = self.conn.execute(
            "SELECT status, imported_rows FROM import_batches"
        ).fetchone()
        self.assertEqual("failed", failed["status"])
        self.assertEqual(0, failed["imported_rows"])


if __name__ == "__main__":
    unittest.main()
