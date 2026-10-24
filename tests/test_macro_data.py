from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from investment_ledger.app.errors import AppError
from investment_ledger.app.ports import Actor, FixedClock
from investment_ledger.db import connect, initialize
from investment_ledger.macro_data import (
    ingest_observations,
    latest_known,
    series_as_of,
)


class MacroDataFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = connect(Path(self.tmp.name) / "ledger.sqlite3")
        initialize(self.conn)
        self.clock = FixedClock(datetime(2026, 11, 20, 2, 0, tzinfo=timezone.utc))
        self.actor = Actor("macro-tester")

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def records(self) -> list[dict[str, object]]:
        return [
            {
                "period_end": "2026-09-30",
                "revision": 0,
                "value": "2.1",
                "published_at": "2026-10-15T09:30:00+08:00",
                "known_at": "2026-10-15T09:31:00+08:00",
                "source_record_id": "cpi-202609-v0",
                "source_name": "stats-cpi-release",
                "unit": "percent",
            },
            {
                "period_end": "2026-09-30",
                "revision": 1,
                "value": "2.2",
                "published_at": "2026-11-15T09:30:00+08:00",
                "known_at": "2026-11-15T09:31:00+08:00",
                "source_record_id": "cpi-202609-v1",
                "source_name": "stats-cpi-revision",
                "unit": "percent",
            },
        ]

    def test_as_of_queries_never_see_future_revision(self) -> None:
        result = ingest_observations(
            self.conn, self.clock, self.actor, "CN_CPI_HEADLINE", self.records()
        )
        self.assertEqual(2, result.inserted)
        self.assertEqual(0, result.duplicates)
        self.assertEqual("2.1", latest_known(
            self.conn, "CN_CPI_HEADLINE", "2026-10-20"
        )[0].value)
        self.assertEqual("2.2", latest_known(
            self.conn, "CN_CPI_HEADLINE", "2026-11-20"
        )[0].value)
        self.assertEqual("2.1", series_as_of(
            self.conn, "CN_CPI_HEADLINE", "2026-10-20"
        )[0].value)

    def test_duplicate_source_record_is_idempotent_but_conflict_is_rejected(self) -> None:
        ingest_observations(
            self.conn, self.clock, self.actor, "CN_CPI_HEADLINE", self.records()
        )
        result = ingest_observations(
            self.conn, self.clock, self.actor, "CN_CPI_HEADLINE", self.records()
        )
        self.assertEqual(0, result.inserted)
        self.assertEqual(2, result.duplicates)
        changed = self.records()[:1]
        changed[0]["value"] = "2.9"
        with self.assertRaisesRegex(AppError, "immutable"):
            ingest_observations(
                self.conn, self.clock, self.actor, "CN_CPI_HEADLINE", changed
            )

    def test_invalid_observation_metadata_is_structured(self) -> None:
        cases = (
            ("published_at", "2026-10-15T09:32:00+08:00", "published_at"),
            ("known_at", "2026-11-21T09:31:00+08:00", "future"),
            ("known_at", "2026-10-15T09:31:00", "timezone"),
            ("value", "not-a-decimal", "decimal"),
            ("unit", "usd", "unit"),
        )
        for field, value, expected in cases:
            with self.subTest(field=field, expected=expected):
                record = self.records()[:1]
                record[0][field] = value
                with self.assertRaises(AppError) as ctx:
                    ingest_observations(
                        self.conn, self.clock, self.actor, "CN_CPI_HEADLINE", record
                    )
                self.assertEqual("macro_validation_failed", ctx.exception.code)
                self.assertIn(expected, ctx.exception.message)

    def test_unknown_series_is_rejected_before_writing(self) -> None:
        with self.assertRaises(AppError) as ctx:
            ingest_observations(
                self.conn, self.clock, self.actor, "NOT_A_SERIES", self.records()
            )
        self.assertEqual("macro_validation_failed", ctx.exception.code)
        self.assertEqual(0, self.conn.execute(
            "SELECT COUNT(*) FROM analysis_observations"
        ).fetchone()[0])

    def test_audit_contains_logical_source_only(self) -> None:
        ingest_observations(
            self.conn, self.clock, self.actor, "CN_CPI_HEADLINE", self.records(),
            request_id="req_macro_1",
        )
        row = self.conn.execute(
            "SELECT action, request_id, detail_json FROM audit_log ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        self.assertEqual("macro.observations.ingest", row["action"])
        self.assertEqual("req_macro_1", row["request_id"])
        detail = json.loads(row["detail_json"])
        self.assertEqual("stats-cpi-release", detail["source_names"][0])
        self.assertNotIn("path", row["detail_json"].lower())
        self.assertNotIn("/Users/", row["detail_json"])


if __name__ == "__main__":
    unittest.main()
