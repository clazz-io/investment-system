import csv
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from investment_ledger.db import connect, initialize
from investment_ledger.holdings import import_holdings, load_snapshot_state
from investment_ledger.replay import serialize_state


class HoldingsImportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.conn = connect(self.root / "ledger.sqlite3")
        initialize(self.conn)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def write_holdings(self, name: str = "holdings.csv") -> Path:
        path = self.root / name
        fields = [
            "证券名称",
            "证券代码",
            "可用数量",
            "当前数量",
            "成本价",
            "市值价",
            "市值",
            "融资负债数量",
            "融资负债金额",
            "市场",
            "股东账号",
        ]
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows([
                {
                    "证券名称": "天铁科技",
                    "证券代码": "601567",
                    "可用数量": "14,600",
                    "当前数量": "14,600",
                    "成本价": "18.50",
                    "市值价": "20.00",
                    "市值": "292,000",
                    "融资负债数量": "--",
                    "融资负债金额": "--",
                    "市场": "上海",
                    "股东账号": "TEST-HOLDINGS-PRIVATE-ID",
                },
                {
                    "证券名称": "平安银行",
                    "证券代码": "000001",
                    "可用数量": "22,800",
                    "当前数量": "22,800",
                    "成本价": "9.20",
                    "市值价": "10.00",
                    "市值": "228,000",
                    "融资负债数量": "0",
                    "融资负债金额": "0",
                    "市场": "深圳",
                    "股东账号": "TEST-HOLDINGS-PRIVATE-ID",
                },
            ])
        return path

    def write_summary(self, name: str = "summary.json", **overrides: str | bool) -> Path:
        payload: dict[str, str | bool] = {
            "net_asset": "420000",
            "cash": "100000",
            "debt": "200000",
            "stock_market_value": "520000",
            "maintenance_ratio": "2.10",
            "state_verified": True,
        }
        payload.update(overrides)
        path = self.root / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_imports_verified_gf_snapshot_and_loads_opening_state(self) -> None:
        holdings_csv = self.write_holdings()
        summary_json = self.write_summary()

        result = import_holdings(
            self.conn,
            account_id="a1",
            broker="gf",
            path=holdings_csv,
            as_of_date="2026-08-08",
            summary_path=summary_json,
        )

        self.assertEqual(2, result.imported_positions)
        self.assertEqual("verified", result.verification_status)
        loaded = load_snapshot_state(self.conn, "a1", "2026-08-08")
        self.assertTrue(loaded.verified)
        self.assertIsNotNone(loaded.state)
        self.assertEqual(Decimal("14600"), loaded.positions["601567"].quantity)
        self.assertEqual(Decimal("100000"), loaded.state.cash)
        self.assertEqual(Decimal("200000"), loaded.state.debt)
        self.assertNotIn("shareholder", json.dumps(serialize_state(loaded.state)).lower())
        self.assertEqual((), loaded.reason_codes)
        self.assertNotIn("TEST-HOLDINGS-PRIVATE-ID", repr(result))
        persisted = json.dumps([
            dict(row)
            for row in self.conn.execute("SELECT * FROM account_snapshot_positions")
        ], ensure_ascii=False)
        self.assertNotIn("TEST-HOLDINGS-PRIVATE-ID", persisted)

    def test_identical_holdings_file_is_idempotent(self) -> None:
        holdings_csv = self.write_holdings()
        summary_json = self.write_summary()

        first = import_holdings(
            self.conn, "a1", "gf", holdings_csv, "2026-08-08", summary_json
        )
        second = import_holdings(
            self.conn, "a1", "gf", holdings_csv, "2026-08-08", summary_json
        )

        self.assertFalse(first.duplicate)
        self.assertTrue(second.duplicate)
        self.assertEqual(first.batch_id, second.batch_id)
        self.assertEqual(2, self.conn.execute(
            "SELECT COUNT(*) FROM account_snapshot_positions"
        ).fetchone()[0])

    def test_missing_summary_imports_unverified_snapshot(self) -> None:
        result = import_holdings(
            self.conn,
            "a1",
            "gf",
            self.write_holdings(),
            "2026-08-08",
        )

        loaded = load_snapshot_state(self.conn, "a1", "2026-08-08")
        self.assertEqual("unverified", result.verification_status)
        self.assertFalse(loaded.verified)
        self.assertEqual(("missing_account_summary",), loaded.reason_codes)
        self.assertIsNone(loaded.state)
        self.assertEqual(Decimal("14600"), loaded.positions["601567"].quantity)

    def test_summary_identity_mismatch_marks_snapshot_unverified(self) -> None:
        result = import_holdings(
            self.conn,
            "a1",
            "gf",
            self.write_holdings(),
            "2026-08-08",
            self.write_summary(net_asset="419998"),
        )

        loaded = load_snapshot_state(self.conn, "a1", "2026-08-08")
        self.assertEqual("unverified", result.verification_status)
        self.assertFalse(loaded.verified)
        self.assertEqual(("nav_reconciliation_failed",), loaded.reason_codes)
        self.assertIsNone(loaded.state)

    def test_different_file_for_same_snapshot_date_is_rejected(self) -> None:
        first = self.write_holdings()
        second = self.write_holdings("different.csv")
        second.write_text(
            second.read_text(encoding="utf-8-sig").replace("14,600", "14,500", 1),
            encoding="utf-8-sig",
        )
        self.write_summary()

        import_holdings(self.conn, "a1", "gf", first, "2026-08-08", self.root / "summary.json")
        with self.assertRaisesRegex(ValueError, "conflicting holdings snapshot"):
            import_holdings(self.conn, "a1", "gf", second, "2026-08-08", self.root / "summary.json")

    def test_changed_summary_for_same_snapshot_is_rejected(self) -> None:
        holdings_csv = self.write_holdings()
        summary_json = self.write_summary()
        import_holdings(self.conn, "a1", "gf", holdings_csv, "2026-08-08", summary_json)
        changed_summary = self.write_summary("changed-summary.json", cash="100001")

        with self.assertRaisesRegex(ValueError, "conflicting holdings snapshot") as raised:
            import_holdings(
                self.conn, "a1", "gf", holdings_csv, "2026-08-08", changed_summary
            )

        self.assertNotIn("TEST-HOLDINGS-PRIVATE-ID", str(raised.exception))

    def test_duplicate_uses_persisted_verification_and_tolerance(self) -> None:
        holdings_csv = self.write_holdings()
        summary_json = self.write_summary(net_asset="419995")

        first = import_holdings(
            self.conn,
            "a1",
            "gf",
            holdings_csv,
            "2026-08-08",
            summary_json,
            Decimal("10"),
        )
        duplicate = import_holdings(
            self.conn,
            "a1",
            "gf",
            holdings_csv,
            "2026-08-08",
            summary_json,
            Decimal("1"),
        )
        stored = self.conn.execute(
            "SELECT verification_status, verification_reasons_json, reconciliation_tolerance "
            "FROM account_snapshots"
        ).fetchone()

        self.assertEqual("verified", first.verification_status)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(first.verification_status, duplicate.verification_status)
        self.assertEqual(first.reason_codes, duplicate.reason_codes)
        self.assertEqual("verified", stored["verification_status"])
        self.assertEqual("[]", stored["verification_reasons_json"])
        self.assertEqual(Decimal("10"), Decimal(stored["reconciliation_tolerance"]))


if __name__ == "__main__":
    unittest.main()
