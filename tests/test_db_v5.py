from __future__ import annotations

import tempfile
import unittest
from unittest.mock import patch

from investment_ledger import db
from pathlib import Path

from investment_ledger.db import SCHEMA_VERSION, connect, initialize, validate_schema


MACRO_TABLES = {
    "analysis_series",
    "analysis_observations",
    "analysis_releases",
    "analysis_transforms",
    "analysis_features",
    "analysis_composites",
    "analysis_composite_values",
    "analysis_policy_events",
    "analysis_transmission_edges",
    "analysis_scenarios",
    "analysis_instrument_exposures",
    "analysis_rule_evaluations",
}


class SchemaV5Tests(unittest.TestCase):
    def test_initialize_creates_macro_schema(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ledger.sqlite3"
            conn = connect(path)
            initialize(conn)
            tables = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            self.assertEqual(
                "6",
                conn.execute(
                    "SELECT CAST(version AS TEXT) FROM schema_migrations WHERE version=6"
                ).fetchone()[0],
            )
            self.assertEqual("7", SCHEMA_VERSION)
            self.assertEqual(SCHEMA_VERSION, conn.execute(
                "SELECT value FROM schema_meta WHERE key = 'schema_version'"
            ).fetchone()["value"])
            self.assertTrue(MACRO_TABLES.issubset(tables))
            self.assertEqual([], validate_schema(conn))
            migration = conn.execute(
                "SELECT description, checksum FROM schema_migrations WHERE version = 5"
            ).fetchone()
            self.assertEqual("macro analysis engine", migration["description"])
            self.assertEqual(64, len(migration["checksum"]))
            conn.close()

    def test_v4_database_migrates_to_v5_once_with_backup(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "ledger.sqlite3"
            conn = connect(path)
            initialize(conn)
            self.assertEqual(SCHEMA_VERSION, conn.execute(
                "SELECT value FROM schema_meta WHERE key = 'schema_version'"
            ).fetchone()["value"])
            for table_name in (
                "analysis_rule_evaluations",
                "analysis_instrument_exposures",
                "analysis_scenarios",
                "analysis_transmission_edges",
                "analysis_policy_events",
                "analysis_composite_values",
                "analysis_composites",
                "analysis_features",
                "analysis_transforms",
                "analysis_releases",
                "analysis_observations",
                "analysis_series",
            ):
                conn.execute(f"DROP TABLE {table_name}")
            conn.execute("DELETE FROM schema_migrations WHERE version >= 5")
            conn.execute(
                "UPDATE schema_meta SET value = '4' WHERE key = 'schema_version'"
            )
            conn.commit()
            conn.close()

            conn = connect(path)
            initialize(conn)
            initialize(conn)
            backups = list((root / "backups").glob("pre-v5-*.sqlite3"))
            self.assertEqual(1, len(backups))
            self.assertEqual(SCHEMA_VERSION, conn.execute(
                "SELECT value FROM schema_meta WHERE key = 'schema_version'"
            ).fetchone()["value"])
            self.assertEqual(1, conn.execute(
                "SELECT COUNT(*) FROM schema_migrations WHERE version = 5"
            ).fetchone()[0])
            conn.close()

    def test_v5_vintage_migration_retains_only_recorded_data_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ledger.sqlite3"
            conn = connect(path)
            self.addCleanup(conn.close)
            legacy_steps = tuple(step for step in db._migration_steps() if step["version"] <= 5)
            with patch.object(db, "_migration_steps", return_value=legacy_steps):
                initialize(conn)
            conn.execute(
                "INSERT INTO analysis_features VALUES "
                "('f','2026-01-01','2026-01-03T00:00:00+00:00','7',NULL,NULL,'up',1,'ready','old','1','[]')"
            )
            conn.execute("INSERT INTO analysis_calls(call_id,subject_type,claim,horizon,evidence_json,"
                         "invalidation,created_at,created_by,review_at,status,outcome_json) "
                         "VALUES('call','sector','synthetic','month','{}','test','2026-01-02T12:00:00Z',"
                         "'fixture','2026-01-04T12:00:00Z','hit','{}')")
            conn.execute("INSERT INTO active_rules VALUES('risk','fixture','2026-01-03T12:00:00Z','test',NULL)")
            conn.commit()
            initialize(conn)
            initialize(conn)
            from investment_ledger.app.queries.sectors import open_calls
            from investment_ledger.cockpit_history import active_rule_id_at
            from datetime import date
            before = open_calls(conn, as_of=date(2026, 1, 2))[0]
            self.assertEqual(("open", None), (before["status"], before["review_at"]))
            self.assertEqual("hit", open_calls(conn, as_of=date(2026, 1, 4))[0]["status"])
            self.assertIsNone(active_rule_id_at(conn, "risk", "2026-01-02T12:00:00Z"))
            self.assertEqual("fixture", active_rule_id_at(conn, "risk", "2026-01-03T12:00:00Z"))
            rows = conn.execute("SELECT known_at, inputs_hash FROM analysis_features").fetchall()
            self.assertEqual([("2026-01-03T00:00:00+00:00", "old")], [tuple(row) for row in rows])
            self.assertEqual(1, len(list((path.parent / "backups").glob("pre-v6-*.sqlite3"))))
            conn.execute(
                "INSERT INTO analysis_features VALUES "
                "('f','2026-01-01','2026-01-04T00:00:00+00:00','8',NULL,NULL,'up',1,'ready','new','1','[]')"
            )
            self.assertEqual(2, conn.execute("SELECT COUNT(*) FROM analysis_features").fetchone()[0])

    def test_macro_observation_constraints_reject_invalid_status(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            conn = connect(Path(directory) / "ledger.sqlite3")
            initialize(conn)
            with self.assertRaisesRegex(Exception, "CHECK constraint"):
                conn.execute(
                    "INSERT INTO analysis_series(series_id, name, scope_type, scope_id, "
                    "category, frequency, unit, seasonal_adjustment, source, "
                    "publication_lag_days, revision_policy, verification_status, definition_sha256, license) "
                    "VALUES('x', 'x', 'market', 'x', 'market', 'D', 'percent', 'NA', 'x', 0, 'none', 'bad', 'h', 'unknown')"
                )
            conn.close()


if __name__ == "__main__":
    unittest.main()
