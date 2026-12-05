import sqlite3
import tempfile
import unittest
from pathlib import Path

from investment_ledger.db import SCHEMA_VERSION, connect, initialize, validate_schema


EXPECTED_TABLES = {
    "accounts",
    "account_snapshots",
    "cash_events",
    "daily_portfolios",
    "decision_snapshots",
    "import_batches",
    "instrument_classifications",
    "instruments",
    "market_prices",
    "replay_events",
    "replay_runs",
    "rule_versions",
    "schema_meta",
    "trades",
    "account_snapshot_positions",
    "corporate_actions",
    "universe_snapshots",
    "universe_members",
    "decision_batches",
    "decision_orders",
    "decision_active_slots",
    "comparison_runs",
    "comparison_events",
    "comparison_daily_portfolios",
    "comparison_daily_positions",
    "weekly_scorecards",
    "rule_experiments",
}


class DatabaseTests(unittest.TestCase):
    def test_initialize_creates_versioned_canonical_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "ledger.sqlite3"
            conn = connect(db_path)
            initialize(conn)

            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            version = conn.execute(
                "SELECT value FROM schema_meta WHERE key = 'schema_version'"
            ).fetchone()[0]

            self.assertEqual(SCHEMA_VERSION, version)
            self.assertTrue(EXPECTED_TABLES.issubset(tables))
            columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(import_batches)")
            }
            self.assertIn("source_kind", columns)
            snapshot_columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(account_snapshots)")
            }
            self.assertTrue({
                "verification_status",
                "verification_reasons_json",
                "reconciliation_tolerance",
            }.issubset(snapshot_columns))
            decision_snapshot_columns = {
                row["name"]: row for row in conn.execute("PRAGMA table_info(decision_snapshots)")
            }
            self.assertTrue(decision_snapshot_columns["available_at"]["notnull"])
            self.assertEqual("'9999-12-31T23:59:59+00:00'", decision_snapshot_columns["available_at"]["dflt_value"])
            universe_member_columns = {
                row["name"]: row for row in conn.execute("PRAGMA table_info(universe_members)")
            }
            self.assertTrue(universe_member_columns["name"]["notnull"])
            self.assertEqual([], validate_schema(conn))
            self.assertEqual(1, conn.execute("PRAGMA foreign_keys").fetchone()[0])
            conn.close()

    def test_initialize_migrates_v1_schema_idempotently(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "ledger.sqlite3"
            conn = connect(db_path)
            conn.executescript(
                """
                CREATE TABLE schema_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                INSERT INTO schema_meta(key, value) VALUES('schema_version', '1');
                CREATE TABLE import_batches (
                    batch_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL REFERENCES accounts(account_id),
                    broker TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    file_sha256 TEXT NOT NULL,
                    imported_at TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('running', 'success', 'failed')),
                    raw_rows INTEGER NOT NULL DEFAULT 0,
                    imported_rows INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    UNIQUE(account_id, file_sha256)
                );
                CREATE TABLE account_snapshots (
                    account_id TEXT NOT NULL,
                    as_of_date TEXT NOT NULL,
                    net_asset TEXT,
                    cash TEXT,
                    debt TEXT,
                    stock_market_value TEXT,
                    maintenance_ratio TEXT,
                    source_batch_id TEXT,
                    PRIMARY KEY(account_id, as_of_date)
                );
                CREATE TABLE universe_members (
                    snapshot_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    source TEXT NOT NULL,
                    eligible INTEGER NOT NULL,
                    classification_status TEXT NOT NULL,
                    exclusion_reason TEXT,
                    PRIMARY KEY(snapshot_id, symbol)
                );
                """
            )

            initialize(conn)
            initialize(conn)

            tables = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(import_batches)")
            }
            version = conn.execute(
                "SELECT value FROM schema_meta WHERE key='schema_version'"
            ).fetchone()["value"]

            self.assertTrue(EXPECTED_TABLES.issubset(tables))
            self.assertEqual(SCHEMA_VERSION, version)
            self.assertIn("source_kind", columns)
            snapshot_columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(account_snapshots)")
            }
            self.assertTrue({
                "verification_status",
                "verification_reasons_json",
                "reconciliation_tolerance",
            }.issubset(snapshot_columns))
            self.assertEqual([], validate_schema(conn))
            conn.close()

    def test_initialize_composes_legacy_comparison_rebuilds_atomically(self) -> None:
        """Old labels plus non-null daily totals rebuild once and retain every comparison child."""
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "ledger.sqlite3")
            initialize(conn)
            tables = ("comparison_events", "comparison_daily_portfolios", "comparison_daily_positions", "weekly_scorecards", "comparison_runs")
            sql = {name: conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone()["sql"] for name in tables}
            conn.execute("PRAGMA foreign_keys = OFF")
            for name in tables:
                conn.execute(f"DROP TABLE {name}")
            conn.execute(sql["comparison_runs"].replace("'backfill_unverified', 'forward'", "'in_sample', 'out_of_sample'"))
            conn.execute(sql["comparison_events"])
            conn.execute(sql["comparison_daily_portfolios"].replace("market_value TEXT,\n    net_asset TEXT,", "market_value TEXT NOT NULL,\n    net_asset TEXT NOT NULL,"))
            conn.execute(sql["comparison_daily_positions"])
            conn.execute(sql["weekly_scorecards"])
            conn.execute("INSERT INTO accounts(account_id, broker, created_at) VALUES('a1', 'b', 't')")
            conn.execute("INSERT INTO instruments(symbol, exchange, name) VALUES('000001', 'SZ', 'A')")
            conn.execute("INSERT INTO universe_snapshots(snapshot_id, week_start, cutoff_ts, account_id, holdings_as_of, source_hashes_json, content_sha256, schema_version, verification_status, created_at) VALUES('u1', 'w', 't', 'a1', 'd', '{}', 'h', '1', 'verified', 't')")
            conn.execute("INSERT INTO rule_versions(rule_id, rules_json, rules_sha256, created_at) VALUES('r1', '{}', 'rh', 't')")
            conn.execute("INSERT INTO comparison_runs VALUES('run', 'a1', 'd', 'd', 'd', '{}', 'oh', 'u1', 'r1', '{}', 'ih', 'in_sample', 'success', 't', 't', NULL)")
            conn.execute("INSERT INTO comparison_events VALUES('run', 'hold', 1, 'x', NULL, 'x', NULL, 'd', NULL, 'x', NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, 'filled', '[]', '{}')")
            conn.execute("INSERT INTO comparison_daily_portfolios VALUES('run', 'hold', 'd', '1', '0', '1', '1', '0', NULL, 1, '[]')")
            conn.execute("INSERT INTO comparison_daily_positions VALUES('run', 'hold', 'd', '000001', '1', '1', '1', '1', 1)")
            conn.execute("INSERT INTO weekly_scorecards VALUES('score', 'run', 'hold', 'w', NULL, NULL, NULL, NULL, 'full', 1, '{}', '[]', '{}', 'sh', '1', 't')")
            conn.commit()
            conn.execute("PRAGMA foreign_keys = ON")

            initialize(conn)
            initialize(conn)

            self.assertEqual('backfill_unverified', conn.execute("SELECT sample_label FROM comparison_runs WHERE run_id = 'run'").fetchone()[0])
            self.assertEqual([], conn.execute("PRAGMA foreign_key_check").fetchall())
            self.assertEqual(1, conn.execute("SELECT count(*) FROM comparison_events").fetchone()[0])
            self.assertEqual(0, conn.execute("PRAGMA table_info(comparison_daily_portfolios)").fetchall()[5][3])
            self.assertFalse(conn.execute("SELECT 1 FROM sqlite_master WHERE name LIKE '%legacy_%'").fetchone())
            conn.close()

    def test_comparison_rebuild_failure_rolls_back_legacy_names_and_data(self) -> None:
        """A child-copy failure cannot leave a half-renamed development-v2 schema."""
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "ledger.sqlite3")
            initialize(conn)
            runs_sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'comparison_runs'").fetchone()["sql"]
            daily_sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'comparison_daily_portfolios'").fetchone()["sql"]
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute("DROP TABLE comparison_daily_portfolios")
            conn.execute("DROP TABLE comparison_runs")
            conn.execute(runs_sql.replace("'backfill_unverified', 'forward'", "'in_sample', 'out_of_sample'"))
            conn.execute(daily_sql.replace("market_value TEXT,\n    net_asset TEXT,", "market_value TEXT NOT NULL,\n    net_asset TEXT NOT NULL,").replace(" CHECK(complete IN (0, 1))", ""))
            conn.execute("INSERT INTO accounts(account_id, broker, created_at) VALUES('a1', 'b', 't')")
            conn.execute("INSERT INTO universe_snapshots(snapshot_id, week_start, cutoff_ts, account_id, holdings_as_of, source_hashes_json, content_sha256, schema_version, verification_status, created_at) VALUES('u1', 'w', 't', 'a1', 'd', '{}', 'h', '1', 'verified', 't')")
            conn.execute("INSERT INTO rule_versions(rule_id, rules_json, rules_sha256, created_at) VALUES('r1', '{}', 'rh', 't')")
            conn.execute("INSERT INTO comparison_runs VALUES('run', 'a1', 'd', 'd', 'd', '{}', 'oh', 'u1', 'r1', '{}', 'ih', 'in_sample', 'success', 't', 't', NULL)")
            conn.execute("INSERT INTO comparison_daily_portfolios VALUES('run', 'hold', 'd', '1', '0', '1', '1', '0', NULL, 2, '[]')")
            conn.commit()
            conn.execute("PRAGMA foreign_keys = ON")

            with self.assertRaises(sqlite3.IntegrityError):
                initialize(conn)

            self.assertEqual('in_sample', conn.execute("SELECT sample_label FROM comparison_runs WHERE run_id = 'run'").fetchone()[0])
            self.assertEqual(2, conn.execute("SELECT complete FROM comparison_daily_portfolios WHERE run_id = 'run'").fetchone()[0])
            self.assertFalse(conn.execute("SELECT 1 FROM sqlite_master WHERE name LIKE '%legacy_%'").fetchone())
            conn.close()

    def test_initialize_migrates_existing_v2_snapshot_columns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "ledger.sqlite3"
            conn = connect(db_path)
            conn.executescript(
                """
                CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                INSERT INTO schema_meta(key, value) VALUES('schema_version', '2');
                CREATE TABLE accounts (
                    account_id TEXT PRIMARY KEY,
                    broker TEXT NOT NULL,
                    account_type TEXT NOT NULL DEFAULT 'cash',
                    base_currency TEXT NOT NULL DEFAULT 'CNY',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE import_batches (
                    batch_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL REFERENCES accounts(account_id),
                    broker TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    file_sha256 TEXT NOT NULL,
                    imported_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    raw_rows INTEGER NOT NULL DEFAULT 0,
                    imported_rows INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    source_kind TEXT NOT NULL DEFAULT 'trades',
                    UNIQUE(account_id, file_sha256)
                );
                CREATE TABLE account_snapshots (
                    account_id TEXT NOT NULL,
                    as_of_date TEXT NOT NULL,
                    net_asset TEXT,
                    cash TEXT,
                    debt TEXT,
                    stock_market_value TEXT,
                    maintenance_ratio TEXT,
                    source_batch_id TEXT,
                    PRIMARY KEY(account_id, as_of_date)
                );
                CREATE TABLE instruments (
                    symbol TEXT PRIMARY KEY,
                    exchange TEXT NOT NULL,
                    name TEXT NOT NULL,
                    asset_type TEXT NOT NULL DEFAULT 'equity'
                );
                CREATE TABLE universe_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    week_start TEXT NOT NULL UNIQUE,
                    cutoff_ts TEXT NOT NULL,
                    account_id TEXT NOT NULL REFERENCES accounts(account_id),
                    holdings_as_of TEXT NOT NULL,
                    source_hashes_json TEXT NOT NULL,
                    content_sha256 TEXT NOT NULL UNIQUE,
                    schema_version TEXT NOT NULL,
                    verification_status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE universe_members (
                    snapshot_id TEXT NOT NULL REFERENCES universe_snapshots(snapshot_id),
                    symbol TEXT NOT NULL REFERENCES instruments(symbol),
                    stage TEXT NOT NULL,
                    source TEXT NOT NULL,
                    eligible INTEGER NOT NULL,
                    classification_status TEXT NOT NULL,
                    exclusion_reason TEXT,
                    PRIMARY KEY(snapshot_id, symbol)
                );
                INSERT INTO accounts(account_id, broker, created_at)
                    VALUES('a1', 'fixture', '2026-08-08T00:00:00+00:00');
                INSERT INTO instruments(symbol, exchange, name)
                    VALUES('601567', 'SSE', 'Legacy Canonical Name');
                INSERT INTO universe_snapshots(
                    snapshot_id, week_start, cutoff_ts, account_id, holdings_as_of,
                    source_hashes_json, content_sha256, schema_version,
                    verification_status, created_at
                ) VALUES(
                    'universe_legacy', '2026-08-10', '2026-08-08T20:00:00+08:00',
                    'a1', '2026-08-08', '{}', 'legacy-hash', '1', 'verified',
                    '2026-08-08T12:00:00+00:00'
                );
                INSERT INTO universe_members(
                    snapshot_id, symbol, stage, source, eligible,
                    classification_status, exclusion_reason
                ) VALUES(
                    'universe_legacy', '601567', 'holding', 'holdings', 1,
                    'verified', NULL
                );
                """
            )

            initialize(conn)
            self.assertEqual("Legacy Canonical Name", conn.execute(
                "SELECT name FROM universe_members WHERE snapshot_id = 'universe_legacy'"
            ).fetchone()[0])
            conn.execute("UPDATE instruments SET name = 'Mutable Name' WHERE symbol = '601567'")
            initialize(conn)

            columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(account_snapshots)")
            }
            self.assertTrue({
                "verification_status",
                "verification_reasons_json",
                "reconciliation_tolerance",
            }.issubset(columns))
            universe_member_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(universe_members)")
            }
            self.assertIn("name", universe_member_columns)
            self.assertEqual("Legacy Canonical Name", conn.execute(
                "SELECT name FROM universe_members WHERE snapshot_id = 'universe_legacy'"
            ).fetchone()[0])
            self.assertEqual(SCHEMA_VERSION, conn.execute(
                "SELECT value FROM schema_meta WHERE key = 'schema_version'"
            ).fetchone()["value"])
            conn.close()

    def test_initialize_rejects_future_schema_without_mutating_tables(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "ledger.sqlite3"
            conn = connect(db_path)
            conn.executescript(
                """
                CREATE TABLE schema_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                INSERT INTO schema_meta(key, value) VALUES('schema_version', '999');
                CREATE TABLE preserved_data (value TEXT NOT NULL);
                """
            )
            before = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }

            with self.assertRaisesRegex(ValueError, "unsupported schema_version"):
                initialize(conn)

            after = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            self.assertEqual(before, after)
            conn.close()

    def test_connect_creates_parent_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "nested" / "ledger.sqlite3"
            conn = connect(db_path)
            self.assertIsInstance(conn, sqlite3.Connection)
            self.assertTrue(db_path.exists())
            conn.close()

    def test_initialize_backfills_unknown_available_at_for_existing_v2_decision_snapshots(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "ledger.sqlite3")
            conn.executescript(
                """
                CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                INSERT INTO schema_meta(key, value) VALUES('schema_version', '2');
                CREATE TABLE decision_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    as_of_date TEXT NOT NULL,
                    scope_type TEXT NOT NULL,
                    scope_id TEXT NOT NULL,
                    signal_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    verification_status TEXT NOT NULL,
                    source TEXT NOT NULL
                );
                INSERT INTO decision_snapshots VALUES(
                    'legacy-evidence', '2026-08-10', 'symbol', '601567', 'classification_gate',
                    '{"status":"verified"}', 'verified', 'fixture'
                );
                """
            )

            initialize(conn)
            initialize(conn)

            legacy = conn.execute(
                "SELECT available_at, verification_status FROM decision_snapshots WHERE snapshot_id = 'legacy-evidence'"
            ).fetchone()
            self.assertEqual("9999-12-31T23:59:59+00:00", legacy["available_at"])
            self.assertEqual("unverified", legacy["verification_status"])
            column = next(row for row in conn.execute("PRAGMA table_info(decision_snapshots)") if row["name"] == "available_at")
            self.assertTrue(column["notnull"])
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO decision_snapshots(snapshot_id, as_of_date, available_at, scope_type, scope_id, "
                    "signal_type, payload_json, verification_status, source) VALUES(?, ?, NULL, ?, ?, ?, ?, ?, ?)",
                    ('null-time', '2026-08-10', 'symbol', '601567', 'classification_gate', '{}', 'unverified', 'fixture'),
                )
            conn.close()

    def test_initialize_backfills_active_slots_and_rejects_conflicts_atomically(self) -> None:
        def legacy_database(path: Path, batches: list[tuple[str, str, str]]) -> sqlite3.Connection:
            conn = connect(path)
            conn.executescript(
                """
                CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                INSERT INTO schema_meta(key, value) VALUES('schema_version', '2');
                CREATE TABLE decision_batches (batch_id TEXT PRIMARY KEY, as_of_date TEXT NOT NULL, status TEXT NOT NULL);
                CREATE TABLE decision_orders (decision_id TEXT PRIMARY KEY, batch_id TEXT NOT NULL, track TEXT NOT NULL);
                """
            )
            conn.executemany(
                "INSERT INTO decision_batches VALUES(?, ?, 'ready')",
                [(batch_id, as_of_date) for batch_id, as_of_date, _ in batches],
            )
            conn.executemany(
                "INSERT INTO decision_orders VALUES(?, ?, ?)",
                [(f'order-{batch_id}', batch_id, track) for batch_id, _, track in batches],
            )
            return conn

        with tempfile.TemporaryDirectory() as tmp:
            success = legacy_database(Path(tmp) / 'success.sqlite3', [('batch-a', '2026-08-10', 'shadow')])
            initialize(success)
            self.assertEqual([('2026-08-10', 'shadow', 'batch-a')], [tuple(row) for row in success.execute(
                'SELECT as_of_date, track, batch_id FROM decision_active_slots'
            )])
            initialize(success)
            success.close()

            conflict = legacy_database(Path(tmp) / 'conflict.sqlite3', [
                ('batch-a', '2026-08-10', 'shadow'), ('batch-b', '2026-08-10', 'shadow'),
            ])
            with self.assertRaises(sqlite3.IntegrityError):
                initialize(conflict)
            self.assertIsNone(conflict.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'decision_active_slots'"
            ).fetchone())
            conflict.close()

    def test_active_slot_backfill_distinguishes_same_batch_duplicates_from_competing_batches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / 'same-batch.sqlite3')
            conn.executescript(
                """
                CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                INSERT INTO schema_meta(key, value) VALUES('schema_version', '2');
                CREATE TABLE decision_batches (batch_id TEXT PRIMARY KEY, as_of_date TEXT NOT NULL, status TEXT NOT NULL);
                CREATE TABLE decision_orders (decision_id TEXT PRIMARY KEY, batch_id TEXT NOT NULL, track TEXT NOT NULL);
                INSERT INTO decision_batches VALUES('batch-a', '2026-08-10', 'ready');
                INSERT INTO decision_orders VALUES('a1', 'batch-a', 'shadow');
                INSERT INTO decision_orders VALUES('a2', 'batch-a', 'shadow');
                """
            )
            initialize(conn)
            self.assertEqual(1, conn.execute('SELECT COUNT(*) FROM decision_active_slots').fetchone()[0])
            conn.close()

    def test_initialize_rebuilds_nullable_available_at_without_losing_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / 'nullable.sqlite3')
            conn.executescript(
                """
                CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                INSERT INTO schema_meta(key, value) VALUES('schema_version', '2');
                CREATE TABLE decision_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    as_of_date TEXT NOT NULL,
                    available_at TEXT,
                    scope_type TEXT NOT NULL,
                    scope_id TEXT NOT NULL,
                    signal_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    verification_status TEXT NOT NULL,
                    source TEXT NOT NULL
                );
                INSERT INTO decision_snapshots VALUES('null-row', '2026-08-10', NULL, 'symbol', '601567', 'classification_gate', '{}', 'verified', 'fixture');
                INSERT INTO decision_snapshots VALUES('known-row', '2026-08-10', '2026-08-10T09:00:00+08:00', 'symbol', '000682', 'classification_gate', '{}', 'verified', 'fixture');
                """
            )
            initialize(conn)
            initialize(conn)
            rows = {row['snapshot_id']: row for row in conn.execute(
                'SELECT snapshot_id, available_at, verification_status FROM decision_snapshots'
            )}
            self.assertEqual({'null-row', 'known-row'}, set(rows))
            self.assertEqual('9999-12-31T23:59:59+00:00', rows['null-row']['available_at'])
            self.assertEqual('unverified', rows['null-row']['verification_status'])
            self.assertEqual('verified', rows['known-row']['verification_status'])
            available = next(row for row in conn.execute('PRAGMA table_info(decision_snapshots)') if row['name'] == 'available_at')
            self.assertTrue(available['notnull'])
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO decision_snapshots(snapshot_id, as_of_date, available_at, scope_type, scope_id, signal_type, payload_json, verification_status, source) "
                    "VALUES('reject-null', '2026-08-10', NULL, 'symbol', '601567', 'classification_gate', '{}', 'unverified', 'fixture')"
                )
            conn.close()

    def test_initialize_rolls_back_nullable_available_at_rebuild_on_invalid_legacy_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / 'nullable-rollback.sqlite3')
            conn.executescript(
                """
                CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                INSERT INTO schema_meta(key, value) VALUES('schema_version', '2');
                CREATE TABLE decision_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    as_of_date TEXT NOT NULL,
                    available_at TEXT,
                    scope_type TEXT NOT NULL,
                    scope_id TEXT NOT NULL,
                    signal_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    verification_status TEXT NOT NULL,
                    source TEXT NOT NULL
                );
                INSERT INTO decision_snapshots VALUES(
                    'invalid-row', '2026-08-10', '2026-08-10T09:00:00+08:00',
                    'symbol', '601567', 'classification_gate', '{}', 'invalid', 'fixture'
                );
                """
            )

            with self.assertRaises(sqlite3.IntegrityError):
                initialize(conn)

            self.assertIsNotNone(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'decision_snapshots'"
            ).fetchone())
            self.assertIsNone(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'decision_snapshots_legacy_nullable'"
            ).fetchone())
            available = next(row for row in conn.execute('PRAGMA table_info(decision_snapshots)') if row['name'] == 'available_at')
            self.assertFalse(available['notnull'])
            self.assertEqual('invalid', conn.execute(
                "SELECT verification_status FROM decision_snapshots WHERE snapshot_id = 'invalid-row'"
            ).fetchone()['verification_status'])
            conn.close()


if __name__ == "__main__":
    unittest.main()
