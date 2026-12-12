import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from investment_ledger.db import connect, initialize
from investment_ledger.locks import exclusive_lock
from investment_ledger.universe import freeze_universe, load_comparison_config


class UniverseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "ledger.sqlite3"
        self.conn = connect(self.db_path)
        initialize(self.conn)
        with self.conn:
            self.conn.execute(
                "INSERT INTO accounts(account_id, broker, created_at) VALUES('a1', 'fixture', '2026-08-08T12:00:00+00:00')"
            )
            self._snapshot("a1", "verified")
            self._instrument("601567", "SH", "Ledger 天铁")
            self._instrument("000682", "SZ", "东方电子")
            self._classification("601567", "verified")
            self._classification("000682", "verified")
            self.conn.execute(
                "INSERT INTO account_snapshot_positions(account_id, as_of_date, symbol, name, quantity, verification_status) "
                "VALUES('a1', '2026-08-08', '601567', 'Ledger 天铁', '100', 'verified')"
            )

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def _instrument(self, symbol: str, exchange: str, name: str) -> None:
        self.conn.execute(
            "INSERT INTO instruments(symbol, exchange, name) VALUES(?, ?, ?)",
            (symbol, exchange, name),
        )

    def _classification(self, symbol: str, status: str) -> None:
        self.conn.execute(
            "INSERT INTO instrument_classifications(classification_id, symbol, valid_from, "
            "verification_status, source) VALUES(?, ?, '2020-01-01', ?, 'fixture')",
            (f"class-{symbol}", symbol, status),
        )

    def _snapshot(self, account_id: str, status: str) -> None:
        self.conn.execute(
            "INSERT INTO account_snapshots(account_id, as_of_date, verification_status) "
            "VALUES(?, '2026-08-08', ?)",
            (account_id, status),
        )

    def write_watchlist(self, updated: str = "2026-08-08", extra: str = "") -> Path:
        path = self.root / "watchlist.md"
        path.write_text(
            f"""---
updated: {updated}
---

## 股票池漏斗
| 阶段 | 标的 |
| --- | --- |
| 观察 | 天铁科技 `601567` |
| 观察 | 东方电子 `000682` |
| 观察 | 中国移动 `0941.HK` |

## 候选池审查表
| 标的 | 结论 |
| --- | --- |
| 东方电子 `000682` | 通过 |
| 东方电子 `000682` | 重复行 |

## 买入区
| 标的 |
| --- |
| 天铁科技 `601567` |

## 聊天暂存区
| 标的 |
| --- |
| 忽略 `000001` |
{extra}
""",
            encoding="utf-8",
        )
        return path

    def freeze(self, watchlist: Path, week_start: str = "2026-08-10"):
        return freeze_universe(
            self.conn,
            account_id="a1",
            week_start=week_start,
            cutoff_ts="2026-08-08T20:00:00+08:00",
            holdings_as_of="2026-08-08",
            watchlist_path=watchlist,
            max_watchlist_age_days=7,
        )

    def test_freeze_parses_named_sections_with_precedence_and_audit_members(self) -> None:
        result = self.freeze(self.write_watchlist())
        members = {item.symbol: item for item in result.members}

        self.assertEqual("holding", members["601567"].stage)
        self.assertEqual("Ledger 天铁", members["601567"].name)
        self.assertEqual("candidate", members["000682"].stage)
        self.assertTrue(members["000682"].eligible)
        self.assertFalse(members["0941.HK"].eligible)
        self.assertEqual("unsupported_exchange_v1", members["0941.HK"].exclusion_reason)
        self.assertNotIn("000001", members)
        self.assertEqual(3, len(members))

    def test_research_pool_does_not_expand_markdown_freeze(self):
        from datetime import datetime, timezone
        from investment_ledger.research_pools import preview, save
        doc, receipt = preview(json.dumps({
            "pool": "synthetic", "version": 1, "source": "fixture",
            "members": [{"exchange": exchange, "code": "99", "name": "research only",
                         "group": "core", "stage": "research"} for exchange in ("SZSE", "HKEX")],
        }))
        save(self.conn, doc, receipt, datetime(2026, 8, 1, tzinfo=timezone.utc))
        result = self.freeze(self.write_watchlist())
        self.assertEqual({"601567", "000682", "0941.HK"}, {item.symbol for item in result.members})

    def test_ambiguous_normalized_name_to_a_or_h_symbol_fails_closed(self) -> None:
        watchlist = self.write_watchlist(extra="""
## 买入区
| 标的 |
| --- |
| 同 名 `000001` |
| 同名 `0941.HK` |
""")

        with self.assertRaisesRegex(ValueError, "ambiguous name-to-symbol"):
            self.freeze(watchlist)

    def test_stale_watchlist_keeps_holdings_eligible_and_excludes_non_holdings(self) -> None:
        result = self.freeze(self.write_watchlist(updated="2026-08-01"))
        members = {item.symbol: item for item in result.members}

        self.assertTrue(members["601567"].eligible)
        self.assertFalse(members["000682"].eligible)
        self.assertEqual("stale_watchlist", members["000682"].exclusion_reason)

    def test_numbered_section_headings_match_the_real_watchlist_format(self) -> None:
        watchlist = self.write_watchlist(updated="2026-08-01")
        numbered = (
            watchlist.read_text(encoding="utf-8")
            .replace("## 股票池漏斗", "## 2. 股票池漏斗")
            .replace("## 候选池审查表", "## 3. 候选池审查表")
            .replace("## 买入区", "## 4. 买入区")
        )
        watchlist.write_text(numbered, encoding="utf-8")

        result = self.freeze(watchlist)
        members = {item.symbol: item for item in result.members}

        self.assertEqual("candidate", members["000682"].stage)
        self.assertEqual("stale_watchlist", members["000682"].exclusion_reason)

    def test_missing_account_snapshot_header_fails_closed(self) -> None:
        with self.conn:
            self.conn.execute(
                "DELETE FROM account_snapshots WHERE account_id = 'a1' AND as_of_date = '2026-08-08'"
            )

        with self.assertRaisesRegex(ValueError, "missing account snapshot"):
            self.freeze(self.write_watchlist())

    def test_verified_zero_position_snapshot_is_valid(self) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO accounts(account_id, broker, created_at) VALUES('a0', 'fixture', '2026-08-08T12:00:00+00:00')"
            )
            self._snapshot("a0", "verified")

        result = freeze_universe(
            self.conn,
            account_id="a0",
            week_start="2026-08-10",
            cutoff_ts="2026-08-08T20:00:00+08:00",
            holdings_as_of="2026-08-08",
            watchlist_path=self.write_watchlist(),
            max_watchlist_age_days=7,
        )

        self.assertFalse(result.duplicate)
        self.assertNotIn("holding", {member.stage for member in result.members})

    def test_unverified_holding_remains_eligible_and_preserves_evidence_status(self) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE account_snapshots SET verification_status = 'unverified' "
                "WHERE account_id = 'a1' AND as_of_date = '2026-08-08'"
            )
            self.conn.execute(
                "UPDATE instrument_classifications SET verification_status = 'unverified' "
                "WHERE symbol = '601567'"
            )

        result = self.freeze(self.write_watchlist())
        holding = {member.symbol: member for member in result.members}["601567"]
        self.assertTrue(holding.eligible)
        self.assertEqual("unverified", holding.classification_status)
        self.assertIsNone(holding.exclusion_reason)
        self.assertEqual("unverified", result.verification_status)

    def test_identical_freeze_is_idempotent_and_conflicting_week_fails(self) -> None:
        watchlist = self.write_watchlist()
        first = self.freeze(watchlist)
        second = self.freeze(watchlist)

        self.assertFalse(first.duplicate)
        self.assertTrue(second.duplicate)
        self.assertEqual(first.snapshot_id, second.snapshot_id)
        with self.assertRaisesRegex(ValueError, "conflicting universe freeze"):
            self.freeze(self.write_watchlist(extra="\n| 新标的 `000333` |"))

    def test_same_week_freeze_for_a_different_account_conflicts(self) -> None:
        watchlist = self.write_watchlist()
        self.freeze(watchlist)
        with self.conn:
            self.conn.execute(
                "INSERT INTO accounts(account_id, broker, created_at) VALUES('a2', 'fixture', '2026-08-08T12:00:00+00:00')"
            )
            self._snapshot("a2", "verified")
            self.conn.execute(
                "INSERT INTO account_snapshot_positions(account_id, as_of_date, symbol, name, quantity, verification_status) "
                "VALUES('a2', '2026-08-08', '601567', 'Ledger 天铁', '100', 'verified')"
            )

        with self.assertRaisesRegex(ValueError, "conflicting universe freeze"):
            freeze_universe(
                self.conn,
                account_id="a2",
                week_start="2026-08-10",
                cutoff_ts="2026-08-08T20:00:00+08:00",
                holdings_as_of="2026-08-08",
                watchlist_path=watchlist,
                max_watchlist_age_days=7,
            )

    def test_watchlist_label_does_not_overwrite_existing_instrument_name(self) -> None:
        first = self.freeze(self.write_watchlist())
        with self.conn:
            self.conn.execute(
                "UPDATE instruments SET name = 'Mutable Name' WHERE symbol = '601567'"
            )
        duplicate = self.freeze(self.write_watchlist())

        self.assertEqual("Mutable Name", self.conn.execute(
            "SELECT name FROM instruments WHERE symbol = '601567'"
        ).fetchone()[0])
        self.assertTrue(duplicate.duplicate)
        self.assertEqual("Ledger 天铁", {
            member.symbol: member.name for member in duplicate.members
        }["601567"])
        self.assertEqual("Ledger 天铁", self.conn.execute(
            "SELECT name FROM universe_members WHERE snapshot_id = ? AND symbol = '601567'",
            (first.snapshot_id,),
        ).fetchone()[0])

    def test_member_insert_failure_rolls_back_all_freeze_writes(self) -> None:
        with self.conn:
            self.conn.execute(
                "CREATE TRIGGER fail_universe_member_insert BEFORE INSERT ON universe_members "
                "BEGIN SELECT RAISE(ABORT, 'forced member insert failure'); END"
            )

        with self.assertRaisesRegex(ValueError, "conflicting universe freeze"):
            self.freeze(self.write_watchlist())

        self.assertIsNone(self.conn.execute(
            "SELECT 1 FROM instruments WHERE symbol = '0941.HK'"
        ).fetchone())
        self.assertEqual(0, self.conn.execute(
            "SELECT COUNT(*) FROM universe_snapshots"
        ).fetchone()[0])
        self.assertEqual(0, self.conn.execute(
            "SELECT COUNT(*) FROM universe_members"
        ).fetchone()[0])

    def test_parser_keeps_a_name_in_a_separate_table_column(self) -> None:
        result = self.freeze(self.write_watchlist(extra="""
## 买入区
| 标的 | 代码 |
| --- | --- |
| 分列名称 | `000333` |
"""))

        members = {item.symbol: item for item in result.members}
        self.assertEqual("分列名称", members["000333"].name)

    def test_comparison_configuration_rejects_unknown_keys_and_nonpositive_tolerance(self) -> None:
        config_path = Path(__file__).parents[1] / "config" / "comparison-v1.json"
        config = load_comparison_config(config_path)
        self.assertEqual(1, config.version)
        self.assertEqual("1.00", str(config.reconciliation_tolerance_cny))

        invalid = self.root / "invalid-config.json"
        payload = json.loads(config_path.read_text(encoding="utf-8"))
        payload["unknown"] = 1
        invalid.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "unknown comparison config keys"):
            load_comparison_config(invalid)
        payload.pop("unknown")
        payload["version"] = True
        invalid.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "unsupported comparison config version"):
            load_comparison_config(invalid)
        payload["version"] = 1
        payload["reconciliation_tolerance_cny"] = "0"
        invalid.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "must be positive"):
            load_comparison_config(invalid)

    def test_exclusive_lock_times_out_in_a_second_process(self) -> None:
        lock_path = self.root / "ledger.sqlite3.lock"
        ready_path = self.root / "lock-ready"
        script = "\n".join((
            "from pathlib import Path",
            "import sys",
            "import time",
            "from investment_ledger.locks import exclusive_lock",
            "with exclusive_lock(Path(sys.argv[1]), 2):",
            "    Path(sys.argv[2]).write_text('ready')",
            "    time.sleep(0.5)",
        ))
        env = os.environ.copy()
        env["PYTHONPATH"] = str(Path(__file__).parents[1] / "src")
        process = subprocess.Popen(
            [sys.executable, "-c", script, str(lock_path), str(ready_path)], env=env
        )
        deadline = time.monotonic() + 2
        while not ready_path.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(ready_path.exists())
        try:
            with self.assertRaisesRegex(TimeoutError, "lock_timeout"):
                with exclusive_lock(lock_path, 0.1):
                    self.fail("second process acquired the lock")
        finally:
            try:
                process.wait(2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        self.assertEqual(0, process.returncode)

    def test_freeze_acquires_lock_before_reading_the_watchlist(self) -> None:
        watchlist = self.write_watchlist()
        original_read_bytes = Path.read_bytes
        lock_held = False

        @contextmanager
        def tracking_lock(_path: Path, _timeout: float):
            nonlocal lock_held
            lock_held = True
            try:
                yield
            finally:
                lock_held = False

        def read_while_locked(path: Path) -> bytes:
            self.assertTrue(lock_held)
            return original_read_bytes(path)

        with patch("investment_ledger.universe.exclusive_lock", tracking_lock), patch.object(
            Path, "read_bytes", read_while_locked
        ):
            self.freeze(watchlist)


if __name__ == "__main__":
    unittest.main()
