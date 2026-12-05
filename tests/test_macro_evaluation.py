from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path

from investment_ledger.app.queries.health import DataHealthService
from investment_ledger.app.queries.validation import validation_result
from investment_ledger.db import connect, initialize
from investment_ledger.macro_evaluation import (
    evaluate_rule_stability,
    replay_state,
    walk_forward_rule,
)


class MacroEvaluationFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = connect(Path(self.tmp.name) / "ledger.sqlite3")
        initialize(self.conn)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def insert_feature(self, *, known_at: str, status: str = "ready") -> None:
        self.conn.execute(
            "INSERT INTO analysis_features(feature_id, as_of, known_at, value, z_score, "
            "percentile, direction, sample_size, status, inputs_hash, transform_version, missing_json) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "TEST_FEATURE", "2026-10-20", known_at, "1.0", None, None,
                "up", 3, status, "input-hash", "test-v1", "[]",
            ),
        )
        self.conn.commit()

    def test_replay_cannot_use_feature_before_release_is_known(self) -> None:
        self.insert_feature(known_at="2026-10-25T09:00:00+00:00")

        before_release = replay_state(self.conn, "TEST_FEATURE", "2026-10-21")
        self.assertEqual("incomplete", before_release.status)
        self.assertEqual((), before_release.blocked_features)
        self.assertEqual(("TEST_FEATURE",), before_release.missing_features)
        self.assertEqual(1, before_release.missing_count)

        after_release = replay_state(self.conn, "TEST_FEATURE", "2026-10-26")
        self.assertEqual("ready", after_release.status)
        self.assertEqual(("TEST_FEATURE",), after_release.available_features)
        self.assertEqual(0, after_release.missing_count)

    def test_rule_report_separates_in_sample_success_from_out_of_sample_failure(self) -> None:
        samples = [
            {"period": "2026-01-01", "prediction": 1, "actual": 1},
            {"period": "2026-01-02", "prediction": 0, "actual": 0},
            {"period": "2026-01-03", "prediction": 1, "actual": 1},
            {"period": "2026-01-04", "prediction": 0, "actual": 0},
            {"period": "2026-02-01", "prediction": 1, "actual": 0},
            {"period": "2026-02-02", "prediction": 0, "actual": 0},
            {"period": "2026-02-03", "prediction": 0, "actual": 0, "invalidated": True},
        ]

        report = evaluate_rule_stability(
            self.conn,
            "TEST_RULE",
            samples,
            ("2026-01-01", "2026-01-31"),
            ("2026-02-01", "2026-02-28"),
            rule_version="rule-v3",
        )
        self.assertEqual("unstable", report.status)
        self.assertEqual(1, report.false_positive_count)
        self.assertEqual(0, report.false_negative_count)
        self.assertEqual(("2026-02-03",), report.invalidation_periods)
        self.assertEqual("1", report.train_coverage)
        self.assertEqual("1", report.test_coverage)
        self.assertEqual(4, report.train_sample_count)
        self.assertEqual(3, report.test_sample_count)
        self.assertEqual("rule-v3", report.rule_version)
        payload = report.to_dict()
        self.assertIn("state_classification_quality", payload)
        self.assertIn("directional_rule_stability", payload)
        self.assertNotIn("return", str(payload).lower())

        stored = self.conn.execute(
            "SELECT rule_id, train_start, test_end, status, metrics_json, model_version "
            "FROM analysis_rule_evaluations"
        ).fetchone()
        self.assertEqual("TEST_RULE", stored["rule_id"])
        self.assertEqual("2026-02-28", stored["test_end"])
        self.assertEqual("unstable", stored["status"])
        self.assertEqual("rule-v3", stored["model_version"])
        self.assertIn("missing_count", stored["metrics_json"])

    def test_walk_forward_reports_missing_future_samples_and_persists_baseline(self) -> None:
        samples = [
            {"period": "2026-01-01", "prediction": 1, "actual": 1},
            {"period": "2026-02-01", "prediction": 1, "actual": 1,
             "known_at": "2026-03-01T00:00:00+00:00"},
            {"period": "2026-02-02", "prediction": 0, "actual": 0},
        ]
        report = walk_forward_rule(
            self.conn,
            "TEST_RULE_MISSING",
            ("2026-01-01", "2026-01-31"),
            ("2026-02-01", "2026-02-28"),
            samples=samples,
        )
        self.assertEqual("blocked", report.status)
        self.assertEqual(1, report.missing_count)
        self.assertEqual("0.5", report.test_coverage)
        self.assertIsNotNone(report.baseline_accuracy)
        self.assertIn("baseline_accuracy", report.to_dict()["directional_rule_stability"])

    def test_health_uses_only_latest_visible_business_day_vintage(self) -> None:
        health = DataHealthService()
        before = health.evaluate(self.conn, as_of=date(2026, 10, 20))
        self.insert_feature(known_at="2026-10-20T17:00:00+00:00", status="blocked")
        self.assertEqual(before, health.evaluate(self.conn, as_of=date(2026, 10, 20)))
        self.insert_feature(known_at="2026-10-26T09:00:00+00:00", status="ready")
        self.assertIn("macro_replay_blocked", {
            issue.code for issue in health.evaluate(self.conn, as_of=date(2026, 10, 25)).blocking
        })
        self.assertNotIn("macro_replay_blocked", {
            issue.code for issue in health.evaluate(self.conn, as_of=date(2026, 10, 26)).blocking
        })
        self.assertEqual(0, validation_result(self.conn)["checks"]["macro_replay_blockers"])

    def test_macro_health_surfaces_missing_series_and_replay_blockers(self) -> None:
        self.insert_feature(known_at="2026-10-25T09:00:00+00:00", status="blocked")
        health = DataHealthService().evaluate(self.conn, as_of=date(2026, 10, 26))
        codes = {issue.code for issue in health.blocking}
        self.assertIn("macro_replay_blocked", codes)
        self.assertIn("macro_series_missing", codes)
        self.assertNotIn("universe_missing", codes)
        validation = validation_result(self.conn)
        problem_codes = {problem["code"] for problem in validation["problems"]}
        self.assertIn("macro_missing_series", problem_codes)
        self.assertIn("macro_replay_blockers", problem_codes)


if __name__ == "__main__":
    unittest.main()
