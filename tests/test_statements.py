import csv
import json
import tempfile
import unittest
from pathlib import Path

from investment_ledger.db import connect, initialize
from investment_ledger.statements import import_statement


class StatementImportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.conn = connect(self.root / "ledger.sqlite3")
        initialize(self.conn)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def write_statement(
        self,
        name: str = "statement.csv",
        *,
        export_marker: str = "first-export",
        deposit_amount: str = "100000",
        deposit_serial: str = "TEST-EVENT-DEPOSIT",
        cash_per_share: str = "0.10",
        share_ratio: str = "0.05",
        account_level_dividend: bool = False,
    ) -> Path:
        path = self.root / name
        fields = [
            "发生日期",
            "发生时间",
            "业务名称",
            "证券代码",
            "证券名称",
            "发生数量",
            "发生金额",
            "每股红利",
            "送股比例",
            "流水号",
            "资金账号",
            "导出说明",
        ]
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows([
                {"发生日期": "2026-08-01", "发生时间": "09:00:00", "业务名称": "银行转证券", "证券代码": "", "证券名称": "", "发生数量": "", "发生金额": deposit_amount, "每股红利": "", "送股比例": "", "流水号": deposit_serial, "资金账号": "TEST-STATEMENT-PRIVATE-ID", "导出说明": export_marker},
                {"发生日期": "2026-08-02", "发生时间": "09:00:00", "业务名称": "证券转银行", "证券代码": "", "证券名称": "", "发生数量": "", "发生金额": "-5000", "每股红利": "", "送股比例": "", "流水号": "TEST-EVENT-WITHDRAWAL", "资金账号": "TEST-STATEMENT-PRIVATE-ID", "导出说明": export_marker},
                {"发生日期": "2026-08-03", "发生时间": "09:00:00", "业务名称": "红利入账", "证券代码": "" if account_level_dividend else "601567", "证券名称": "" if account_level_dividend else "天铁科技", "发生数量": "", "发生金额": "200", "每股红利": "" if account_level_dividend else cash_per_share, "送股比例": "", "流水号": "TEST-EVENT-DIVIDEND", "资金账号": "TEST-STATEMENT-PRIVATE-ID", "导出说明": export_marker},
                {"发生日期": "2026-08-04", "发生时间": "09:00:00", "业务名称": "融资利息", "证券代码": "", "证券名称": "", "发生数量": "", "发生金额": "-50", "每股红利": "", "送股比例": "", "流水号": "TEST-EVENT-INTEREST", "资金账号": "TEST-STATEMENT-PRIVATE-ID", "导出说明": export_marker},
                {"发生日期": "2026-08-05", "发生时间": "09:00:00", "业务名称": "送股", "证券代码": "601567", "证券名称": "天铁科技", "发生数量": "100", "发生金额": "", "每股红利": "", "送股比例": share_ratio, "流水号": "TEST-EVENT-STOCK", "资金账号": "TEST-STATEMENT-PRIVATE-ID", "导出说明": export_marker},
                {"发生日期": "2026-08-06", "发生时间": "09:00:00", "业务名称": "其他", "证券代码": "", "证券名称": "", "发生数量": "", "发生金额": "0", "每股红利": "", "送股比例": "", "流水号": "", "资金账号": "TEST-STATEMENT-PRIVATE-ID", "导出说明": export_marker},
            ])
        return path

    def write_production_shape_statement(self) -> tuple[Path, tuple[str, ...]]:
        path = self.root / "production-shape.csv"
        fields = [
            "业务日期",
            "发生时间",
            "流水序号",
            "资金账号",
            "证券代码",
            "证券名称",
            "业务标志名称",
            "成交数量",
            "成交价格",
            "净佣金",
            "印花税",
            "过户费",
            "证管费",
            "经手费",
            "其他费",
            "清算金额",
            "货币名称",
            "委托编号",
            "应计利息",
        ]
        serials = (
            "SANITIZED-SERIAL-DIVIDEND",
            "SANITIZED-SERIAL-BONUS",
            "SANITIZED-SERIAL-RIGHTS",
            "SANITIZED-SERIAL-IPO",
            "SANITIZED-SERIAL-WARRANT",
        )
        rows = [
            ("2026-07-01", serials[0], "601567", "示例甲", "股息入账", "0.0000", "123.4500"),
            ("2026-07-02", serials[1], "601567", "示例甲", "红股入账", "50.0000", "0.0000"),
            ("2026-07-03", serials[2], "000001", "示例乙", "配股入账", "100.0000", "0.0000"),
            ("2026-07-04", serials[3], "301001", "示例丙", "新股入账", "500.0000", "0.0000"),
            ("2026-07-05", serials[4], "580001", "示例丁", "权证上账", "1000.0000", "0.0000"),
            ("2026-07-06", "", "600000", "示例戊", "证券买入", "100.0000", "-1000.0000"),
        ]
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            handle.write(",".join(fields) + "\r\n")
            writer = csv.writer(handle, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
            for event_date, serial, symbol, name, business, quantity, amount in rows:
                writer.writerow([
                    f"\t{event_date}\t",
                    "\t15:00:02\t",
                    f"\t{serial}\t" if serial else "\t\t",
                    "\tSANITIZED-CASH-ACCOUNT\t",
                    f"\t{symbol}\t",
                    name,
                    business,
                    f"\t{quantity}\t",
                    "\t0.0000\t",
                    "\t0.0000\t",
                    "\t0.0000\t",
                    "\t0.0000\t",
                    "\t0.0000\t",
                    "\t0.0000\t",
                    "\t0.0000\t",
                    f"\t{amount}\t",
                    "人民币",
                    "\tSANITIZED-ORDER\t",
                    "\t0.0000\t",
                ])
        return path, serials

    def test_imports_gf_cash_flows_and_corporate_actions(self) -> None:
        statement_csv = self.write_statement()

        result = import_statement(self.conn, "a1", "gf", statement_csv)

        self.assertEqual(1, result.external_deposits)
        self.assertEqual(1, result.external_withdrawals)
        self.assertEqual(1, result.financing_costs)
        self.assertEqual(2, result.corporate_actions)
        self.assertNotIn("资金账号", json.dumps(result.to_dict(), ensure_ascii=False))
        self.assertNotIn("TEST-STATEMENT-PRIVATE-ID", json.dumps(result.to_dict()))
        self.assertNotIn("TEST-EVENT-DEPOSIT", json.dumps(result.to_dict()))
        self.assertEqual(1, result.ignored_rows)
        self.assertEqual(("ignored_business_type",), result.reason_codes)
        cash_events = self.conn.execute(
            "SELECT event_type, amount FROM cash_events ORDER BY event_at"
        ).fetchall()
        self.assertEqual(
            [
                ("external_deposit", "100000"),
                ("external_withdrawal", "-5000"),
                ("financing_interest", "-50"),
            ],
            [(row["event_type"], row["amount"]) for row in cash_events],
        )
        actions = self.conn.execute(
            "SELECT action_type, cash_per_share, share_ratio, verification_status "
            "FROM corporate_actions ORDER BY action_date"
        ).fetchall()
        self.assertEqual(
            [
                ("cash_dividend", "0.10", None, "verified"),
                ("share_change", None, "0.05", "verified"),
            ],
            [tuple(row) for row in actions],
        )
        persisted = json.dumps([
            dict(row)
            for table in ("cash_events", "corporate_actions", "import_batches")
            for row in self.conn.execute(f"SELECT * FROM {table}")
        ], ensure_ascii=False)
        self.assertNotIn("TEST-STATEMENT-PRIVATE-ID", persisted)
        self.assertNotIn("TEST-EVENT-DEPOSIT", persisted)

    def test_identical_statement_file_is_idempotent(self) -> None:
        path = self.write_statement()

        first = import_statement(self.conn, "a1", "gf", path)
        second = import_statement(self.conn, "a1", "gf", path)

        self.assertFalse(first.duplicate)
        self.assertTrue(second.duplicate)
        self.assertEqual(first.batch_id, second.batch_id)
        self.assertEqual(3, self.conn.execute("SELECT COUNT(*) FROM cash_events").fetchone()[0])
        self.assertEqual(2, self.conn.execute("SELECT COUNT(*) FROM corporate_actions").fetchone()[0])

    def test_account_level_dividend_is_unverified(self) -> None:
        path = self.write_statement(account_level_dividend=True)

        import_statement(self.conn, "a1", "gf", path)

        action = self.conn.execute(
            "SELECT verification_status, cash_per_share FROM corporate_actions "
            "WHERE action_type = 'cash_dividend'"
        ).fetchone()
        self.assertEqual("unverified", action["verification_status"])
        self.assertIsNone(action["cash_per_share"])

    def test_overlapping_export_deduplicates_financial_events(self) -> None:
        first = self.write_statement("first.csv", export_marker="first-export")
        overlap = self.write_statement("overlap.csv", export_marker="overlap-export")

        import_statement(self.conn, "a1", "gf", first)
        result = import_statement(self.conn, "a1", "gf", overlap)

        self.assertFalse(result.duplicate)
        self.assertEqual(3, self.conn.execute("SELECT COUNT(*) FROM cash_events").fetchone()[0])
        self.assertEqual(2, self.conn.execute("SELECT COUNT(*) FROM corporate_actions").fetchone()[0])
        batch = self.conn.execute(
            "SELECT imported_rows FROM import_batches WHERE source_path LIKE '%overlap.csv'"
        ).fetchone()
        self.assertEqual(0, batch["imported_rows"])

    def test_corrected_event_with_same_serial_is_rejected(self) -> None:
        first = self.write_statement("first.csv")
        corrected = self.write_statement(
            "corrected.csv", export_marker="corrected-export", deposit_amount="100001"
        )
        import_statement(self.conn, "a1", "gf", first)

        with self.assertRaisesRegex(ValueError, "conflicting statement event") as raised:
            import_statement(self.conn, "a1", "gf", corrected)

        self.assertNotIn("TEST-EVENT-DEPOSIT", str(raised.exception))
        self.assertEqual(3, self.conn.execute("SELECT COUNT(*) FROM cash_events").fetchone()[0])

    def test_equivalent_decimal_scales_deduplicate_but_changed_term_conflicts(self) -> None:
        first = self.write_statement("first.csv")
        equivalent = self.write_statement(
            "equivalent.csv",
            export_marker="scaled-export",
            deposit_amount="100000.00",
            cash_per_share="0.100",
            share_ratio="0.0500",
        )
        changed = self.write_statement(
            "changed-term.csv",
            export_marker="changed-term-export",
            deposit_amount="100000.00",
            cash_per_share="0.101",
            share_ratio="0.0500",
        )

        import_statement(self.conn, "a1", "gf", first)
        import_statement(self.conn, "a1", "gf", equivalent)

        self.assertEqual(3, self.conn.execute("SELECT COUNT(*) FROM cash_events").fetchone()[0])
        self.assertEqual(2, self.conn.execute("SELECT COUNT(*) FROM corporate_actions").fetchone()[0])
        with self.assertRaisesRegex(ValueError, "conflicting statement event"):
            import_statement(self.conn, "a1", "gf", changed)

    def test_financial_event_without_serial_fails_closed(self) -> None:
        path = self.write_statement(deposit_serial="")

        with self.assertRaisesRegex(ValueError, "missing stable event serial") as raised:
            import_statement(self.conn, "a1", "gf", path)

        self.assertNotIn("TEST-STATEMENT-PRIVATE-ID", str(raised.exception))

    def test_imports_sanitized_production_shape_without_persisting_private_fields(self) -> None:
        """Dropping any production alias or action mapping must break this import contract."""
        path, serials = self.write_production_shape_statement()

        first = import_statement(self.conn, "a1", "gf", path)
        duplicate = import_statement(self.conn, "a1", "gf", path)

        self.assertEqual(0, first.external_deposits)
        self.assertEqual(0, first.external_withdrawals)
        self.assertEqual(0, first.financing_costs)
        self.assertEqual(5, first.corporate_actions)
        self.assertEqual(1, first.ignored_rows)
        self.assertEqual(("ignored_business_type",), first.reason_codes)
        self.assertFalse(first.duplicate)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(first.batch_id, duplicate.batch_id)

        actions = self.conn.execute(
            "SELECT action_date, action_type, cash_amount, cash_per_share, quantity_delta, "
            "share_ratio, verification_status FROM corporate_actions ORDER BY action_date"
        ).fetchall()
        self.assertEqual(
            [
                ("2026-07-01", "cash_dividend", "123.4500", None, None, None, "unverified"),
                ("2026-07-02", "share_change", None, None, "50.0000", None, "verified"),
                ("2026-07-03", "share_change", None, None, "100.0000", None, "verified"),
                ("2026-07-04", "share_change", None, None, "500.0000", None, "verified"),
                ("2026-07-05", "share_change", None, None, "1000.0000", None, "verified"),
            ],
            [tuple(row) for row in actions],
        )
        self.assertEqual(0, self.conn.execute("SELECT COUNT(*) FROM cash_events").fetchone()[0])

        persisted = json.dumps([
            dict(row)
            for table in ("cash_events", "corporate_actions", "import_batches")
            for row in self.conn.execute(f"SELECT * FROM {table}")
        ], ensure_ascii=False)
        self.assertNotIn("SANITIZED-CASH-ACCOUNT", persisted)
        self.assertNotIn("SANITIZED-ORDER", persisted)
        for serial in serials:
            self.assertNotIn(serial, persisted)


if __name__ == "__main__":
    unittest.main()
