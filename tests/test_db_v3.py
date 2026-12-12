import tempfile
import unittest
from pathlib import Path

from investment_ledger.db import (
    SCHEMA_VERSION,
    account_reference,
    connect,
    initialize,
    validate_schema,
)


def _create_v2_database(path: Path) -> None:
    conn = connect(path)
    try:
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
            INSERT INTO accounts(account_id, broker, created_at)
                VALUES('acct-legacy', 'gf', '2026-01-01T00:00:00+00:00');
            """
        )
        conn.commit()
    finally:
        conn.close()


class V3MigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = self.root / "ledger.sqlite3"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_v2_database_migrates_with_backup_and_backfill(self) -> None:
        _create_v2_database(self.db)
        conn = connect(self.db)
        try:
            initialize(conn)
            self.assertEqual([], validate_schema(conn))
            version = conn.execute(
                "SELECT value FROM schema_meta WHERE key = 'schema_version'"
            ).fetchone()[0]
            self.assertEqual(SCHEMA_VERSION, version)
            self.assertEqual(
                account_reference("acct-legacy"),
                conn.execute(
                    "SELECT account_ref FROM accounts WHERE account_id = 'acct-legacy'"
                ).fetchone()[0],
            )
            migrations = {
                row["version"] for row in conn.execute(
                    "SELECT version FROM schema_migrations"
                )
            }
            self.assertIn(3, migrations)
        finally:
            conn.close()
        backups = list((self.root / "backups").glob("pre-v3-*.sqlite3"))
        self.assertEqual(1, len(backups))

    def test_repeated_initialize_does_not_duplicate_backups(self) -> None:
        _create_v2_database(self.db)
        for _ in range(2):
            conn = connect(self.db)
            try:
                initialize(conn)
            finally:
                conn.close()
        conn = connect(self.db)
        try:
            initialize(conn)
        finally:
            conn.close()
        backups = list((self.root / "backups").glob("pre-v3-*.sqlite3"))
        self.assertEqual(1, len(backups))

    def test_interrupted_v3_migration_can_be_retried(self) -> None:
        _create_v2_database(self.db)
        conn = connect(self.db)
        try:
            initialize(conn)
            # Simulate an interruption that rolled the version stamps back
            # while keeping the already-created tables (idempotent re-run).
            conn.execute("DELETE FROM schema_migrations")
            conn.execute(
                "INSERT INTO schema_meta(key, value) VALUES('schema_version', '2') "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            )
            conn.commit()
            initialize(conn)
            self.assertEqual([], validate_schema(conn))
            version = conn.execute(
                "SELECT value FROM schema_meta WHERE key = 'schema_version'"
            ).fetchone()[0]
            self.assertEqual(SCHEMA_VERSION, version)
        finally:
            conn.close()

    def test_fresh_initialize_records_baseline_migration(self) -> None:
        conn = connect(self.db)
        try:
            initialize(conn)
            self.assertEqual([], validate_schema(conn))
            web_tables = {
                "exchange_calendar",
                "audit_log",
                "job_runs",
                "documents",
                "report_artifacts",
                "active_rules",
                "api_tokens",
                "schema_migrations",
                "analysis_sectors",
                "analysis_sector_members",
                "analysis_sector_states",
                "analysis_inference_runs",
                "analysis_weight_sets",
                "analysis_calls",
            }
            tables = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            self.assertTrue(web_tables.issubset(tables))
            columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(decision_batches)")
            }
            self.assertTrue({"packet_json", "decided_by"}.issubset(columns))
            versions = {
                row["version"] for row in conn.execute(
                    "SELECT version FROM schema_migrations"
                )
            }
            self.assertEqual({3, 4, 5, 6}, versions - {7})
            self.assertIn(7, versions)
        finally:
            conn.close()
        self.assertFalse((self.root / "backups").exists())

    def test_v3_database_migrates_to_latest_with_backup(self) -> None:
        conn = connect(self.db)
        try:
            initialize(conn)
            # Simulate a database left at v3: undo the v4 step only.
            conn.executescript(
                """
                DROP TABLE IF EXISTS analysis_calls;
                DROP TABLE IF EXISTS analysis_weight_sets;
                DROP TABLE IF EXISTS analysis_inference_runs;
                DROP TABLE IF EXISTS analysis_sector_states;
                DROP TABLE IF EXISTS analysis_sector_members;
                DROP TABLE IF EXISTS analysis_sectors;
                DROP TABLE IF EXISTS analysis_rule_evaluations;
                DROP TABLE IF EXISTS analysis_instrument_exposures;
                DROP TABLE IF EXISTS analysis_scenarios;
                DROP TABLE IF EXISTS analysis_transmission_edges;
                DROP TABLE IF EXISTS analysis_policy_events;
                DROP TABLE IF EXISTS analysis_composite_values;
                DROP TABLE IF EXISTS analysis_composites;
                DROP TABLE IF EXISTS analysis_features;
                DROP TABLE IF EXISTS analysis_transforms;
                DROP TABLE IF EXISTS analysis_releases;
                DROP TABLE IF EXISTS analysis_observations;
                DROP TABLE IF EXISTS analysis_series;
                DELETE FROM schema_migrations WHERE version = 4;
                DELETE FROM schema_migrations WHERE version >= 5;
                UPDATE schema_meta SET value = '3' WHERE key = 'schema_version';
                """
            )
            conn.commit()
            initialize(conn)
            self.assertEqual([], validate_schema(conn))
            self.assertEqual(
                SCHEMA_VERSION,
                conn.execute(
                    "SELECT value FROM schema_meta WHERE key = 'schema_version'"
                ).fetchone()[0],
            )
        finally:
            conn.close()
        backups = list((self.root / "backups").glob("pre-v4-*.sqlite3"))
        self.assertEqual(1, len(backups))
        self.assertEqual([], list((self.root / "backups").glob("pre-v3-*.sqlite3")))


if __name__ == "__main__":
    unittest.main()
