from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from investment_ledger.db import connect, initialize
from investment_ledger.evolution import (
    evaluate_rule_evolution,
    record_experiment_decision,
    start_experiment_testing,
)


RULES = {
    "version": 1,
    "single_stock_active_limit": "0.08",
    "industry_active_limit": "0.20",
    "industry_chain_active_limit": "0.25",
    "profit_driver_active_limit": "0.30",
    "profit_driver_absolute_limit": "0.35",
    "cash_target_min": "0.10",
    "cash_red_min": "0.05",
    "stock_to_nav_red_max": "1.10",
}


class EvolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.conn = connect(self.root / "ledger.sqlite3")
        initialize(self.conn)
        with self.conn:
            self.conn.execute(
                "INSERT INTO accounts(account_id, broker, account_type, created_at) "
                "VALUES('a1', 'fixture', 'cash', '2026-01-01T00:00:00+00:00')"
            )
            self.conn.execute(
                "INSERT INTO instruments(symbol, exchange, name, asset_type) "
                "VALUES('000001', 'SZSE', 'Fixture', 'equity')"
            )
            self.conn.execute(
                "INSERT INTO rule_versions(rule_id, rules_json, rules_sha256, created_at) "
                "VALUES('rules-1', ?, 'rules-sha', '2026-01-01T00:00:00+00:00')",
                (json.dumps(RULES, sort_keys=True),),
            )
            self.conn.execute(
                "INSERT INTO universe_snapshots(snapshot_id, week_start, cutoff_ts, "
                "account_id, holdings_as_of, source_hashes_json, content_sha256, "
                "schema_version, verification_status, created_at) VALUES(" 
                "'universe-1', '2026-01-05', '2026-01-04T08:00:00+00:00', "
                "'a1', '2026-01-02', '{}', 'universe-sha', '1', 'verified', "
                "'2026-01-04T08:00:00+00:00')"
            )

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def add_run(
        self,
        run_id: str,
        day: str,
        reason: str | None,
        *,
        sample_label: str = "forward",
        action: str = "cash_buy",
        execution_status: str = "blocked",
        evidence_verified: bool = True,
        comparable: bool = True,
        detail: dict[str, object] | None = None,
        sequence_no: int = 1,
        source_id: str | None = None,
        run_status: str = "success",
        date_to: str | None = None,
        rule_id: str = "rules-1",
        scoring_sha256: str = "scoring-sha",
        total_score: str = "70",
        maximum_drawdown: str = "-0.05",
        time_weighted_return: str = "-0.02",
        manifest_adjustment: str | None = None,
        manifest_entry_close: str = "10",
        stable_source_id: bool = True,
    ) -> tuple[str, str]:
        run_end = day if date_to is None else date_to
        event_id = f"{run_id}:actual:{sequence_no}"
        scorecard_id = f"scorecard-{run_id}"
        payload = {
            "evidence_verified": evidence_verified,
            "trade_type": action,
            **(detail or {}),
        }
        with self.conn:
            self.conn.execute(
                "INSERT INTO comparison_runs(run_id, account_id, date_from, date_to, "
                "opening_snapshot_date, opening_state_json, opening_state_sha256, "
                "universe_snapshot_id, rule_id, cost_model_json, input_sha256, "
                "sample_label, status, started_at, completed_at) VALUES(" 
                "?, 'a1', ?, ?, ?, '{}', ?, 'universe-1', ?, "
                "'{\"attribution_tolerance_cny\":\"1.00\"}', ?, ?, "
                "?, '2026-01-01T00:00:00+00:00', "
                "'2026-01-01T00:01:00+00:00')",
                (
                    run_id,
                    day,
                    run_end,
                    day,
                    f"opening-{run_id}",
                    rule_id,
                    f"input-{run_id}",
                    sample_label,
                    run_status,
                ),
            )
            if reason is not None:
                self.conn.execute(
                    "INSERT INTO comparison_events(run_id, track, sequence_no, source_type, "
                    "source_id, intent_source, decision_date, execution_date, symbol, action, "
                    "requested_quantity, filled_quantity, requested_weight, fill_price, "
                    "gross_amount, commission, stamp_duty, fees, slippage, execution_status, "
                    "reason_codes_json, detail_json) VALUES(" 
                    "?, 'actual', ?, 'evolution_fixture', ?, 'pretrade-plan', ?, ?, '000001', "
                    "?, '100', ?, NULL, '10', '1000', '1', '0', '1', '0', ?, ?, ?)",
                    (
                        run_id,
                        sequence_no,
                        None
                        if not stable_source_id
                        else source_id or f"source-{run_id}-{sequence_no}",
                        day,
                        day,
                        action,
                        "100" if execution_status in {"filled", "partial"} else "0",
                        execution_status,
                        json.dumps([reason]),
                        json.dumps(payload, sort_keys=True),
                    ),
                )
            if manifest_adjustment is not None:
                manifest = {
                    "manifest_version": 2,
                    "week_start": day,
                    "trading_dates": [day],
                    "attribution_tolerance_cny": "1.00",
                    "benchmark_symbols": [],
                    "plans": {
                        day: {"actual": None, "filtered": None, "shadow": None}
                    },
                    "price_adjustments": {"000001": manifest_adjustment},
                    "price_bars": {
                        day: {
                            "000001": {
                                "symbol": "000001",
                                "trade_date": day,
                                "adjustment": manifest_adjustment,
                                "open": manifest_entry_close,
                                "high": manifest_entry_close,
                                "low": manifest_entry_close,
                                "close": manifest_entry_close,
                                "volume": "1000",
                                "previous_trade_date": None,
                                "previous_close": None,
                            }
                        }
                    },
                }
                canonical = json.dumps(
                    manifest, ensure_ascii=True, sort_keys=True, separators=(",", ":")
                )
                manifest_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
                manifest["input_sha256"] = f"input-{run_id}"
                self.conn.execute(
                    "INSERT INTO comparison_events(run_id, track, sequence_no, source_type, "
                    "source_id, intent_source, decision_date, execution_date, symbol, action, "
                    "requested_quantity, filled_quantity, requested_weight, fill_price, "
                    "gross_amount, commission, stamp_duty, fees, slippage, execution_status, "
                    "reason_codes_json, detail_json) VALUES(" 
                    "?, 'hold', 9999, 'scoring_manifest', ?, 'comparison_manifest', ?, ?, "
                    "NULL, 'scoring_manifest', NULL, NULL, NULL, NULL, NULL, NULL, NULL, "
                    "NULL, NULL, 'filled', '[]', ?)",
                    (run_id, manifest_hash, day, day, json.dumps(manifest, sort_keys=True)),
                )
            self.conn.execute(
                "INSERT INTO weekly_scorecards(scorecard_id, run_id, track, week_start, "
                "process_score, risk_score, execution_score, total_score, "
                "evidence_completeness, comparable, component_json, unavailable_json, "
                "performance_json, scoring_sha256, report_version, created_at) VALUES(" 
                "?, ?, 'actual', ?, '40', '20', '10', ?, '1', ?, '{}', '[]', ?, "
                "?, 'scoring-v1', '2026-01-01T00:02:00+00:00')",
                (
                    scorecard_id,
                    run_id,
                    day,
                    total_score,
                    int(comparable),
                    json.dumps(
                        {
                            "available": True,
                            "maximum_drawdown": maximum_drawdown,
                            "time_weighted_return": time_weighted_return,
                        },
                        sort_keys=True,
                    ),
                    scoring_sha256,
                ),
            )
        return event_id, scorecard_id

    def add_event(
        self,
        run_id: str,
        day: str,
        reason: str,
        sequence_no: int,
        *,
        action: str = "cash_buy",
        execution_status: str = "blocked",
        detail: dict[str, object] | None = None,
        stable_source_id: bool = True,
    ) -> str:
        payload = {
            "evidence_verified": True,
            "trade_type": action,
            **(detail or {}),
        }
        with self.conn:
            self.conn.execute(
                "INSERT INTO comparison_events(run_id, track, sequence_no, source_type, "
                "source_id, intent_source, decision_date, execution_date, symbol, action, "
                "requested_quantity, filled_quantity, requested_weight, fill_price, "
                "gross_amount, commission, stamp_duty, fees, slippage, execution_status, "
                "reason_codes_json, detail_json) VALUES(" 
                "?, 'actual', ?, 'evolution_fixture', ?, 'pretrade-plan', ?, ?, '000001', "
                "?, '100', ?, NULL, '10', '1000', '1', '0', '1', '0', ?, ?, ?)",
                (
                    run_id,
                    sequence_no,
                    None if not stable_source_id else f"source-{run_id}-{sequence_no}",
                    day,
                    day,
                    action,
                    "100" if execution_status in {"filled", "partial"} else "0",
                    execution_status,
                    json.dumps([reason]),
                    json.dumps(payload, sort_keys=True),
                ),
            )
        return f"{run_id}:actual:{sequence_no}"

    def add_prices(
        self,
        entry_day: str,
        future_bars: int = 20,
        *,
        adjustment: str = "qfq",
        base: int = 10,
    ) -> None:
        start = date.fromisoformat(entry_day)
        with self.conn:
            for offset in range(future_bars + 1):
                day = (start + timedelta(days=offset)).isoformat()
                price = str(base + offset / 10)
                self.conn.execute(
                    "INSERT OR IGNORE INTO market_prices(symbol, trade_date, open, high, "
                    "low, close, volume, adjustment, source) VALUES(" 
                    "'000001', ?, ?, ?, ?, ?, '1000', ?, 'fixture')",
                    (day, price, price, price, price, adjustment),
                )

    def manifest(self, run_id: str) -> dict[str, object]:
        row = self.conn.execute(
            "SELECT detail_json FROM comparison_events WHERE run_id = ? "
            "AND source_type = 'scoring_manifest'",
            (run_id,),
        ).fetchone()
        self.assertIsNotNone(row)
        return json.loads(str(row["detail_json"]))

    def replace_manifest(
        self,
        run_id: str,
        manifest: dict[str, object],
        *,
        rehash: bool = True,
    ) -> None:
        frozen = dict(manifest)
        frozen.pop("input_sha256", None)
        manifest_hash = hashlib.sha256(
            json.dumps(
                frozen, ensure_ascii=True, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
        ).hexdigest()
        with self.conn:
            self.conn.execute(
                "UPDATE comparison_events SET detail_json = ?, "
                "source_id = CASE WHEN ? THEN ? ELSE source_id END "
                "WHERE run_id = ? AND source_type = 'scoring_manifest'",
                (json.dumps(manifest, sort_keys=True), int(rehash), manifest_hash, run_id),
            )

    def replace_metrics(self, metrics: dict[str, object]) -> None:
        experiment_id = str(self.experiment()["experiment_id"])
        with self.conn:
            self.conn.execute(
                "UPDATE rule_experiments SET metrics_json = ? WHERE experiment_id = ?",
                (json.dumps(metrics, sort_keys=True, separators=(",", ":")), experiment_id),
            )

    def experiment(self) -> dict[str, object]:
        row = self.conn.execute(
            "SELECT * FROM rule_experiments ORDER BY rule_key LIMIT 1"
        ).fetchone()
        self.assertIsNotNone(row)
        return dict(row)

    def experiment_for_scoring(self, scoring_sha256: str) -> dict[str, object]:
        for row in self.conn.execute(
            "SELECT * FROM rule_experiments ORDER BY created_at, experiment_id"
        ):
            metrics = json.loads(str(row["metrics_json"]))
            if metrics.get("scoring_sha256") == [scoring_sha256]:
                return dict(row)
        self.fail(f"no experiment for scoring hash {scoring_sha256}")

    def start_single_stock_test(self) -> tuple[str, str]:
        self.add_run(
            "run-testing-candidate",
            "2026-01-05",
            "single_stock_hard_limit",
            detail={
                "old_rule": {"single_stock_active_limit": "0.08"},
                "proposed_rule": {"single_stock_active_limit": "0.07"},
            },
        )
        evaluate_rule_evolution(self.conn, "2026-01-05")
        experiment_id = str(self.experiment()["experiment_id"])
        with patch(
            "investment_ledger.evolution._today",
            return_value=date(2026, 1, 6),
            create=True,
        ):
            start_experiment_testing(
                self.conn,
                experiment_id,
                "testing-reviewer",
                "forward test approved",
                "2026-01-12",
            )
        metrics = json.loads(str(self.experiment()["metrics_json"]))
        testing_rule_id = metrics["audit"]["testing_approval"]["testing_rule_id"]
        return experiment_id, str(testing_rule_id)

    def test_one_occurrence_creates_diagnostic_observation_with_exact_ids(self) -> None:
        event_id, scorecard_id = self.add_run(
            "run-1", "2026-01-05", "late_entry", action="cash_buy"
        )

        result = evaluate_rule_evolution(self.conn, "2026-01-05")

        self.assertEqual(1, result.observations_created)
        self.assertEqual(0, result.candidates_created)
        experiment = self.experiment()
        self.assertEqual("observation", experiment["lifecycle_status"])
        evidence = json.loads(str(experiment["trigger_evidence_json"]))
        self.assertEqual("run-1", evidence["forward"][0]["run_id"])
        self.assertEqual(event_id, evidence["forward"][0]["event_id"])
        self.assertEqual(scorecard_id, evidence["forward"][0]["scorecard_id"])
        self.assertEqual("insufficient evidence", result.recommendations[0]["recommendation"])

    def test_verified_process_event_survives_incomplete_comparison_run(self) -> None:
        event_id, scorecard_id = self.add_run(
            "run-incomplete",
            "2026-01-05",
            "plan_deviation",
            run_status="incomplete",
        )

        result = evaluate_rule_evolution(self.conn, "2026-01-05")

        self.assertEqual(1, result.observations_created)
        evidence = json.loads(str(self.experiment()["trigger_evidence_json"]))
        self.assertEqual(event_id, evidence["forward"][0]["event_id"])
        self.assertEqual(scorecard_id, evidence["forward"][0]["scorecard_id"])

    def test_scoring_hash_is_exact_and_ambiguity_fails_closed(self) -> None:
        _event_id, original_scorecard_id = self.add_run(
            "run-two-scores", "2026-01-05", "late_entry"
        )
        with self.conn:
            self.conn.execute(
                "INSERT INTO weekly_scorecards(scorecard_id, run_id, track, week_start, "
                "process_score, risk_score, execution_score, total_score, "
                "evidence_completeness, comparable, component_json, unavailable_json, "
                "performance_json, scoring_sha256, report_version, created_at) VALUES(" 
                "'scorecard-run-two-scores-v2', 'run-two-scores', 'actual', "
                "'2026-01-05', '40', '20', '10', '70', '1', 1, '{}', '[]', '{}', "
                "'scoring-sha-v2', 'scoring-v2', '2026-01-01T00:03:00+00:00')"
            )

        with self.assertRaisesRegex(ValueError, "ambiguous scoring_sha256"):
            evaluate_rule_evolution(self.conn, "2026-01-05")
        self.assertEqual(
            0,
            self.conn.execute("SELECT COUNT(*) FROM rule_experiments").fetchone()[0],
        )

        selected = evaluate_rule_evolution(
            self.conn, "2026-01-05", scoring_sha256="scoring-sha"
        )
        self.assertEqual(1, selected.observations_created)
        evidence = json.loads(str(self.experiment()["trigger_evidence_json"]))
        self.assertEqual(original_scorecard_id, evidence["forward"][0]["scorecard_id"])

        alternate = evaluate_rule_evolution(
            self.conn, "2026-01-05", scoring_sha256="scoring-sha-v2"
        )
        self.assertEqual(1, alternate.observations_created)
        self.assertEqual(
            2,
            self.conn.execute("SELECT COUNT(*) FROM rule_experiments").fetchone()[0],
        )
        frozen = json.loads(str(self.experiment()["trigger_evidence_json"]))
        self.assertEqual(original_scorecard_id, frozen["forward"][0]["scorecard_id"])

    def test_unknown_scoring_hash_selects_no_scorecard(self) -> None:
        self.add_run("run-score-miss", "2026-01-05", "late_entry")

        result = evaluate_rule_evolution(
            self.conn, "2026-01-05", scoring_sha256="not-present"
        )

        self.assertEqual(0, result.observations_created)
        self.assertEqual((), result.recommendations)

    def test_mixed_scoring_hashes_fail_globally_and_explicit_hashes_stay_separate(self) -> None:
        self.add_run("run-score-a", "2026-01-05", "late_entry")
        self.add_run(
            "run-score-b",
            "2026-01-12",
            "late_entry",
            scoring_sha256="scoring-sha-v2",
        )

        with self.assertRaisesRegex(ValueError, "ambiguous scoring_sha256"):
            evaluate_rule_evolution(self.conn, "2026-01-12")

        first = evaluate_rule_evolution(
            self.conn, "2026-01-12", scoring_sha256="scoring-sha"
        )
        second = evaluate_rule_evolution(
            self.conn, "2026-01-12", scoring_sha256="scoring-sha-v2"
        )

        self.assertEqual(1, first.observations_created)
        self.assertEqual(1, second.observations_created)
        self.assertEqual(
            2,
            self.conn.execute("SELECT COUNT(*) FROM rule_experiments").fetchone()[0],
        )

    def test_run_ending_after_cutoff_is_excluded_from_all_denominators(self) -> None:
        self.add_run(
            "run-unfinished",
            "2026-01-05",
            "late_entry",
            date_to="2026-01-09",
        )

        result = evaluate_rule_evolution(self.conn, "2026-01-05")

        self.assertEqual(0, result.observations_created)
        self.assertEqual(0, len(result.recommendations))

    def test_neutral_executed_events_never_create_an_observation(self) -> None:
        for number, offset in enumerate((0, 7, 14, 21), start=1):
            day = (date(2026, 1, 5) + timedelta(days=offset)).isoformat()
            self.add_run(f"run-executed-{number}", day, "executed")

        result = evaluate_rule_evolution(self.conn, "2026-02-01")

        self.assertEqual(0, result.observations_created)
        self.assertEqual(0, result.candidates_created)
        self.assertEqual(0, len(result.recommendations))

    def test_controlled_active_limit_reason_remains_observable(self) -> None:
        self.add_run("run-profit-driver", "2026-01-05", "profit_driver_limit")

        result = evaluate_rule_evolution(self.conn, "2026-01-05")

        self.assertEqual(1, result.observations_created)
        self.assertEqual(
            "profit_driver_limit:cash_buy", self.experiment()["rule_key"]
        )

    def test_replayed_source_trade_counts_once_across_runs(self) -> None:
        entry_day = "2026-01-05"
        for number in range(10):
            self.add_run(
                f"run-replay-{number}",
                entry_day,
                "poor_entry",
                execution_status="filled",
                source_id="same-broker-trade",
                manifest_adjustment="raw",
            )
        self.add_prices(entry_day, adjustment="raw")

        result = evaluate_rule_evolution(self.conn, "2026-01-25")

        self.assertEqual(1, result.mature_samples)
        self.assertEqual(0, result.candidates_created)
        metrics = json.loads(str(self.experiment()["metrics_json"]))
        self.assertEqual(1, metrics["forward"]["mature_trade_count"])

    def test_event_study_uses_integrity_checked_manifest_adjustment_and_freezes_maturity(self) -> None:
        entry_day = "2026-01-05"
        self.add_run(
            "run-frozen-raw",
            entry_day,
            "poor_entry",
            execution_status="filled",
            manifest_adjustment="raw",
        )
        self.add_prices(entry_day, adjustment="raw")

        evaluate_rule_evolution(self.conn, "2026-01-25")
        before = json.loads(str(self.experiment()["trigger_evidence_json"]))
        sample = before["forward"][0]["event_study"]
        self.assertEqual("raw", sample["adjustment"])
        self.assertEqual("2026-01-25", sample["horizons"]["20"]["trade_date"])
        self.assertIn("bar_sha256", sample["horizons"]["20"])

        self.add_prices(entry_day, adjustment="qfq", base=100)
        with self.conn:
            self.conn.execute(
                "UPDATE market_prices SET close = '999' WHERE symbol = '000001' "
                "AND trade_date = '2026-01-25' AND adjustment = 'raw'"
            )
        evaluate_rule_evolution(self.conn, "2026-01-25")
        after = json.loads(str(self.experiment()["trigger_evidence_json"]))

        self.assertEqual(before, after)

    def test_invalid_manifest_hash_makes_event_study_unavailable(self) -> None:
        self.add_run(
            "run-invalid-manifest",
            "2026-01-05",
            "poor_entry",
            execution_status="filled",
            manifest_adjustment="raw",
        )
        self.add_prices("2026-01-05", adjustment="raw")
        with self.conn:
            self.conn.execute(
                "UPDATE comparison_events SET source_id = 'tampered' "
                "WHERE run_id = 'run-invalid-manifest' AND source_type = 'scoring_manifest'"
            )

        result = evaluate_rule_evolution(self.conn, "2026-01-25")

        self.assertEqual(0, result.mature_samples)
        evidence = json.loads(str(self.experiment()["trigger_evidence_json"]))
        self.assertEqual("missing", evidence["forward"][0]["event_study"]["status"])
        self.assertEqual(
            "scoring_manifest_hash_mismatch",
            evidence["forward"][0]["event_study"]["unavailable_reason"],
        )

    def test_manifest_input_hash_mismatch_fails_event_study_closed(self) -> None:
        self.add_run(
            "run-manifest-input-mismatch",
            "2026-01-05",
            "poor_entry",
            execution_status="filled",
            manifest_adjustment="raw",
        )
        self.add_prices("2026-01-05", adjustment="raw")
        manifest = self.manifest("run-manifest-input-mismatch")
        manifest["input_sha256"] = "different-run-input"
        self.replace_manifest("run-manifest-input-mismatch", manifest)

        evaluate_rule_evolution(self.conn, "2026-01-25")

        evidence = json.loads(str(self.experiment()["trigger_evidence_json"]))
        self.assertEqual(
            "scoring_manifest_input_mismatch",
            evidence["forward"][0]["event_study"]["unavailable_reason"],
        )

    def test_manifest_v2_structural_mismatch_fails_event_study_closed(self) -> None:
        run_id = "run-manifest-structure-mismatch"
        day = "2026-01-05"
        self.add_run(
            run_id,
            day,
            "poor_entry",
            execution_status="filled",
            manifest_adjustment="raw",
        )
        self.add_prices(day, adjustment="raw")
        manifest = self.manifest(run_id)
        manifest["price_bars"][day]["000001"]["adjustment"] = "qfq"
        self.replace_manifest(run_id, manifest)

        evaluate_rule_evolution(self.conn, "2026-01-25")

        evidence = json.loads(str(self.experiment()["trigger_evidence_json"]))
        self.assertEqual(
            "scoring_manifest_structure_invalid",
            evidence["forward"][0]["event_study"]["unavailable_reason"],
        )

    def test_frozen_event_study_cache_is_bound_to_scoring_and_manifest(self) -> None:
        day = "2026-01-05"
        stable_source = "broker-trade-cache-identity"
        self.add_run(
            "run-cache-raw",
            day,
            "poor_entry",
            execution_status="filled",
            source_id=stable_source,
            scoring_sha256="scoring-raw",
            manifest_adjustment="raw",
            manifest_entry_close="10",
        )
        self.add_prices(day, adjustment="raw", base=10)
        evaluate_rule_evolution(
            self.conn, "2026-01-25", scoring_sha256="scoring-raw"
        )

        self.add_run(
            "run-cache-qfq",
            day,
            "poor_entry",
            execution_status="filled",
            source_id=stable_source,
            scoring_sha256="scoring-qfq",
            manifest_adjustment="qfq",
            manifest_entry_close="100",
        )
        self.add_prices(day, adjustment="qfq", base=100)

        evaluate_rule_evolution(
            self.conn, "2026-01-25", scoring_sha256="scoring-qfq"
        )

        experiment = self.experiment_for_scoring("scoring-qfq")
        evidence = json.loads(str(experiment["trigger_evidence_json"]))
        sample = evidence["forward"][0]["event_study"]
        manifest_row = self.conn.execute(
            "SELECT source_id FROM comparison_events WHERE run_id = 'run-cache-qfq' "
            "AND source_type = 'scoring_manifest'"
        ).fetchone()
        self.assertEqual("scoring-qfq", sample["scoring_sha256"])
        self.assertEqual(manifest_row["source_id"], sample["manifest_sha256"])
        self.assertIn("cache_key", sample)
        self.assertEqual("qfq", sample["adjustment"])
        self.assertEqual("qfq", sample["horizons"]["20"]["adjustment"])
        self.assertEqual("0.02", sample["horizons"]["20"]["return"])

    def test_frozen_event_study_rejects_changed_adjustment_identity(self) -> None:
        self.add_run(
            "run-frozen-adjustment",
            "2026-01-05",
            "poor_entry",
            execution_status="filled",
            manifest_adjustment="raw",
        )
        self.add_prices("2026-01-05", adjustment="raw")
        evaluate_rule_evolution(self.conn, "2026-01-25")
        trigger = json.loads(str(self.experiment()["trigger_evidence_json"]))
        trigger["forward"][0]["event_study"]["adjustment"] = "qfq"
        with self.conn:
            self.conn.execute(
                "UPDATE rule_experiments SET trigger_evidence_json = ?",
                (json.dumps(trigger, sort_keys=True, separators=(",", ":")),),
            )

        evaluate_rule_evolution(self.conn, "2026-01-25")

        evidence = json.loads(str(self.experiment()["trigger_evidence_json"]))
        self.assertEqual(
            "frozen_event_study_identity_mismatch",
            evidence["forward"][0]["event_study"]["unavailable_reason"],
        )

    def test_frozen_event_study_rejects_changed_entry_bar_identity(self) -> None:
        self.add_run(
            "run-frozen-entry",
            "2026-01-05",
            "poor_entry",
            execution_status="filled",
            manifest_adjustment="raw",
        )
        self.add_prices("2026-01-05", adjustment="raw")
        evaluate_rule_evolution(self.conn, "2026-01-25")
        trigger = json.loads(str(self.experiment()["trigger_evidence_json"]))
        trigger["forward"][0]["event_study"]["entry_bar"]["close"] = "999"
        with self.conn:
            self.conn.execute(
                "UPDATE rule_experiments SET trigger_evidence_json = ?",
                (json.dumps(trigger, sort_keys=True, separators=(",", ":")),),
            )

        evaluate_rule_evolution(self.conn, "2026-01-25")

        evidence = json.loads(str(self.experiment()["trigger_evidence_json"]))
        self.assertEqual(
            "frozen_event_study_identity_mismatch",
            evidence["forward"][0]["event_study"]["unavailable_reason"],
        )

    def test_four_distinct_forward_weeks_create_candidate_idempotently(self) -> None:
        for number, offset in enumerate((0, 7, 14, 21), start=1):
            day = (date(2026, 1, 5) + timedelta(days=offset)).isoformat()
            self.add_run(f"run-{number}", day, "late_entry")

        first = evaluate_rule_evolution(self.conn, "2026-02-01")
        experiment_before = self.experiment()
        second = evaluate_rule_evolution(self.conn, "2026-02-01")
        experiment_after = self.experiment()

        self.assertEqual(1, first.candidates_created)
        self.assertEqual("candidate", experiment_before["lifecycle_status"])
        self.assertEqual(0, second.observations_created)
        self.assertEqual(0, second.candidates_created)
        self.assertEqual(experiment_before, experiment_after)
        metrics = json.loads(str(experiment_after["metrics_json"]))
        self.assertEqual(4, metrics["forward"]["distinct_valid_weeks"])

    def test_ten_distinct_trades_require_all_windows_mature_as_of_through_date(self) -> None:
        entry_day = "2026-01-05"
        self.add_run(
            "run-trades",
            entry_day,
            "poor_entry",
            execution_status="filled",
            manifest_adjustment="qfq",
        )
        for sequence_no in range(2, 11):
            self.add_event(
                "run-trades",
                entry_day,
                "poor_entry",
                sequence_no,
                execution_status="filled",
            )
        self.add_prices(entry_day, future_bars=20)

        early = evaluate_rule_evolution(self.conn, "2026-01-14")
        early_row = self.experiment()
        early_metrics = json.loads(str(early_row["metrics_json"]))
        self.assertEqual("observation", early_row["lifecycle_status"])
        self.assertEqual(0, early.mature_samples)
        self.assertEqual(10, early.pending_samples)
        self.assertEqual(0, early_metrics["forward"]["mature_trade_count"])

        mature = evaluate_rule_evolution(self.conn, "2026-01-25")
        mature_metrics = json.loads(str(self.experiment()["metrics_json"]))
        self.assertEqual(1, mature.candidates_created)
        self.assertEqual(10, mature.mature_samples)
        self.assertEqual(0, mature.pending_samples)
        self.assertEqual(10, mature_metrics["forward"]["mature_trade_count"])

        backdated = evaluate_rule_evolution(self.conn, "2026-01-14")
        frozen_metrics = json.loads(str(self.experiment()["metrics_json"]))
        self.assertEqual(0, backdated.mature_samples)
        self.assertEqual(10, backdated.pending_samples)
        self.assertEqual("candidate", self.experiment()["lifecycle_status"])
        self.assertEqual("2026-01-25", frozen_metrics["evaluated_through"])

    def test_three_repeated_red_events_create_candidate_in_one_week(self) -> None:
        self.add_run("run-red", "2026-01-05", "fomo_red")
        self.add_event("run-red", "2026-01-05", "fomo_red", 2)
        self.add_event("run-red", "2026-01-05", "fomo_red", 3)

        result = evaluate_rule_evolution(self.conn, "2026-01-05")

        self.assertEqual(1, result.candidates_created)
        metrics = json.loads(str(self.experiment()["metrics_json"]))
        self.assertEqual(3, metrics["forward"]["repeated_red_behavior_count"])

    def test_forward_p0_safety_event_creates_only_non_relaxing_candidate(self) -> None:
        self.add_run(
            "run-p0",
            "2026-01-05",
            "single_stock_hard_limit:000001",
            detail={
                "old_rule": {"single_stock_active_limit": "0.08"},
                "proposed_rule": {"single_stock_active_limit": "0.07"},
            },
        )

        result = evaluate_rule_evolution(self.conn, "2026-01-05")

        self.assertEqual(1, result.candidates_created)
        experiment = self.experiment()
        self.assertEqual("candidate", experiment["lifecycle_status"])
        self.assertEqual(
            {"single_stock_active_limit": "0.07"},
            json.loads(str(experiment["proposed_rule_json"])),
        )
        self.assertNotIn("higher exposure", json.dumps(result.recommendations))

    def test_null_source_ids_cannot_satisfy_any_candidate_threshold(self) -> None:
        for number, offset in enumerate((0, 7, 14, 21), start=1):
            day = (date(2026, 1, 5) + timedelta(days=offset)).isoformat()
            self.add_run(
                f"run-null-week-{number}",
                day,
                "late_entry",
                stable_source_id=False,
            )
        self.add_run(
            "run-null-red",
            "2026-01-05",
            "fomo_red",
            stable_source_id=False,
        )
        self.add_event(
            "run-null-red",
            "2026-01-05",
            "fomo_red",
            2,
            stable_source_id=False,
        )
        self.add_event(
            "run-null-red",
            "2026-01-05",
            "fomo_red",
            3,
            stable_source_id=False,
        )
        self.add_run(
            "run-null-p0",
            "2026-01-05",
            "single_stock_hard_limit",
            stable_source_id=False,
            detail={"proposed_rule": {"single_stock_active_limit": "0.07"}},
        )

        result = evaluate_rule_evolution(self.conn, "2026-02-01")

        self.assertEqual(0, result.candidates_created)
        self.assertEqual(3, result.observations_created)
        rows = self.conn.execute(
            "SELECT lifecycle_status, metrics_json FROM rule_experiments ORDER BY rule_key"
        ).fetchall()
        self.assertEqual(["observation"] * 3, [row["lifecycle_status"] for row in rows])
        for row in rows:
            metrics = json.loads(str(row["metrics_json"]))["forward"]
            self.assertEqual(0, metrics["distinct_valid_weeks"])
            self.assertEqual(0, metrics["repeated_red_behavior_count"])
            self.assertEqual(0, metrics["safety_event_count"])
            self.assertGreater(metrics["unstable_source_occurrence_count"], 0)

    def test_backfill_and_unverified_evidence_cannot_create_candidate(self) -> None:
        for number in range(4):
            day = (date(2026, 1, 5) + timedelta(days=number * 7)).isoformat()
            self.add_run(
                f"backfill-{number}",
                day,
                "single_stock_hard_limit",
                sample_label="backfill_unverified",
            )
        self.add_run(
            "forward-unverified",
            "2026-02-02",
            "single_stock_hard_limit",
            evidence_verified=False,
        )

        result = evaluate_rule_evolution(self.conn, "2026-02-02")

        self.assertEqual(1, result.observations_created)
        self.assertEqual(0, result.candidates_created)
        experiment = self.experiment()
        self.assertEqual("observation", experiment["lifecycle_status"])
        evidence = json.loads(str(experiment["trigger_evidence_json"]))
        self.assertEqual(4, len(evidence["in_sample"]))
        self.assertEqual([], evidence["forward"])

    def test_actual_shadow_claim_requires_comparable_scorecard(self) -> None:
        self.add_run(
            "run-claim",
            "2026-01-05",
            "actual_vs_shadow_underperformance",
            comparable=False,
            detail={"claim_type": "actual_vs_shadow"},
        )

        result = evaluate_rule_evolution(self.conn, "2026-01-05")

        self.assertEqual(0, result.observations_created)
        self.assertEqual(0, len(result.recommendations))
        self.assertEqual(
            0,
            self.conn.execute("SELECT COUNT(*) FROM rule_experiments").fetchone()[0],
        )

    def test_p0_relaxation_is_rejected_without_partial_write(self) -> None:
        self.add_run(
            "run-relax",
            "2026-01-05",
            "single_stock_hard_limit",
            detail={
                "old_rule": {"single_stock_active_limit": "0.08"},
                "proposed_rule": {"single_stock_active_limit": "0.09"},
            },
        )

        with self.assertRaisesRegex(ValueError, "relax P0 hard limit"):
            evaluate_rule_evolution(self.conn, "2026-01-05")

        self.assertEqual(
            0,
            self.conn.execute("SELECT COUNT(*) FROM rule_experiments").fetchone()[0],
        )

    def test_event_old_rule_must_exactly_match_persisted_p0_baseline(self) -> None:
        self.add_run(
            "run-false-baseline",
            "2026-01-05",
            "single_stock_hard_limit",
            detail={
                "old_rule": {"single_stock_active_limit": "0.20"},
                "proposed_rule": {"single_stock_active_limit": "0.10"},
            },
        )

        with self.assertRaisesRegex(ValueError, "old_rule does not match persisted"):
            evaluate_rule_evolution(self.conn, "2026-01-05")

        self.assertEqual(
            0,
            self.conn.execute("SELECT COUNT(*) FROM rule_experiments").fetchone()[0],
        )

    def test_testing_requires_future_start_and_concrete_versioned_rule(self) -> None:
        for number, offset in enumerate((0, 7, 14, 21), start=1):
            day = (date(2026, 1, 5) + timedelta(days=offset)).isoformat()
            self.add_run(f"run-manual-{number}", day, "late_entry")
        evaluate_rule_evolution(self.conn, "2026-02-01")
        manual_experiment_id = str(self.experiment()["experiment_id"])
        with patch(
            "investment_ledger.evolution._today",
            return_value=date(2026, 2, 2),
            create=True,
        ):
            with self.assertRaisesRegex(ValueError, "concrete versioned proposal"):
                start_experiment_testing(
                    self.conn,
                    manual_experiment_id,
                    "reviewer",
                    "manual idea",
                    "2026-02-09",
                )

        self.conn.execute("DELETE FROM rule_experiments")
        self.add_run(
            "run-future-start",
            "2026-03-02",
            "single_stock_hard_limit",
            detail={"proposed_rule": {"single_stock_active_limit": "0.07"}},
        )
        evaluate_rule_evolution(self.conn, "2026-03-02")
        experiment_id = str(self.experiment()["experiment_id"])
        with patch(
            "investment_ledger.evolution._today",
            return_value=date(2026, 3, 9),
            create=True,
        ):
            with self.assertRaisesRegex(ValueError, "strictly in the future"):
                start_experiment_testing(
                    self.conn,
                    experiment_id,
                    "reviewer",
                    "not future",
                    "2026-03-09",
                )

    def test_testing_persists_deterministic_rule_version_and_separate_approval_audit(self) -> None:
        experiment_id, testing_rule_id = self.start_single_stock_test()

        rule = self.conn.execute(
            "SELECT rules_json, rules_sha256 FROM rule_versions WHERE rule_id = ?",
            (testing_rule_id,),
        ).fetchone()
        self.assertIsNotNone(rule)
        payload = json.loads(str(rule["rules_json"]))
        self.assertEqual("0.07", payload["single_stock_active_limit"])
        self.assertEqual(RULES["industry_active_limit"], payload["industry_active_limit"])
        experiment = self.experiment()
        self.assertEqual("testing", experiment["lifecycle_status"])
        self.assertIsNone(experiment["approved_by"])
        metrics = json.loads(str(experiment["metrics_json"]))
        approval = metrics["audit"]["testing_approval"]
        self.assertEqual("rules-1", approval["baseline_rule_id"])
        self.assertEqual(testing_rule_id, approval["testing_rule_id"])
        self.assertEqual("testing-reviewer", approval["approved_by"])
        self.assertEqual(experiment_id, experiment["experiment_id"])

    def test_testing_approval_freezes_full_metric_contract(self) -> None:
        _experiment_id, testing_rule_id = self.start_single_stock_test()

        metrics = json.loads(str(self.experiment()["metrics_json"]))
        approval = metrics["audit"]["testing_approval"]
        expected = {
            "contract_version": 1,
            "target": {
                "reason": "single_stock_hard_limit:cash_buy",
                "metric": "target_violation_rate",
                "numerator": "distinct_forward_weeks_with_target_reason",
                "denominator": "distinct_completed_forward_weeks",
                "comparison": "lower",
            },
            "sample_threshold": {
                "operator": "any",
                "checks": [
                    {
                        "metric": "completed_weeks",
                        "comparison": "greater_than_or_equal",
                        "value": 4,
                    },
                    {
                        "metric": "mature_trade_count",
                        "comparison": "greater_than_or_equal",
                        "value": 10,
                    },
                ],
            },
            "non_degradation_checks": [
                {
                    "metric": "average_compliance_score",
                    "comparison": "greater_than_or_equal",
                },
                {
                    "metric": "maximum_drawdown",
                    "comparison": "greater_than_or_equal",
                },
                {
                    "metric": "tail_return",
                    "comparison": "greater_than_or_equal",
                },
            ],
            "baseline_rule_id": "rules-1",
            "testing_rule_id": testing_rule_id,
            "scoring_sha256": "scoring-sha",
        }
        expected_hash = hashlib.sha256(
            json.dumps(
                expected, ensure_ascii=True, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
        ).hexdigest()
        self.assertEqual(expected, approval["metric_contract"])
        self.assertEqual(expected_hash, approval["metric_contract_sha256"])

    def test_testing_evaluation_consumes_frozen_sample_threshold(self) -> None:
        _experiment_id, testing_rule_id = self.start_single_stock_test()
        metrics = json.loads(str(self.experiment()["metrics_json"]))
        approval = metrics["audit"]["testing_approval"]
        contract = approval["metric_contract"]
        contract["sample_threshold"]["checks"][0]["value"] = 5
        approval["metric_contract_sha256"] = hashlib.sha256(
            json.dumps(
                contract, ensure_ascii=True, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
        ).hexdigest()
        self.replace_metrics(metrics)
        for number, offset in enumerate((7, 14, 21, 28), start=1):
            day = (date(2026, 1, 5) + timedelta(days=offset)).isoformat()
            self.add_run(
                f"run-frozen-threshold-{number}",
                day,
                None,
                rule_id=testing_rule_id,
                total_score="72",
                maximum_drawdown="-0.04",
                time_weighted_return="-0.01",
            )

        evaluate_rule_evolution(self.conn, "2026-02-02", scoring_sha256="scoring-sha")

        testing = json.loads(str(self.experiment()["metrics_json"]))["testing"]
        self.assertEqual(4, testing["completed_weeks"])
        self.assertFalse(testing["sample_qualified"])
        self.assertFalse(testing["promotion_eligible"])
        self.assertIn("minimum_forward_sample_missing", testing["unavailable_reasons"])

    def test_testing_evaluation_and_promotion_reject_invalid_metric_contract(self) -> None:
        experiment_id, testing_rule_id = self.start_single_stock_test()
        metrics = json.loads(str(self.experiment()["metrics_json"]))
        approval = metrics["audit"]["testing_approval"]
        contract = approval["metric_contract"]
        contract["target"]["denominator"] = "mutable_all_runs"
        approval["metric_contract_sha256"] = hashlib.sha256(
            json.dumps(
                contract, ensure_ascii=True, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
        ).hexdigest()
        self.replace_metrics(metrics)
        for number, offset in enumerate((7, 14, 21, 28), start=1):
            day = (date(2026, 1, 5) + timedelta(days=offset)).isoformat()
            self.add_run(
                f"run-invalid-contract-{number}",
                day,
                None,
                rule_id=testing_rule_id,
                total_score="72",
                maximum_drawdown="-0.04",
                time_weighted_return="-0.01",
            )

        evaluate_rule_evolution(self.conn, "2026-02-02", scoring_sha256="scoring-sha")

        testing = json.loads(str(self.experiment()["metrics_json"]))["testing"]
        self.assertFalse(testing["promotion_eligible"])
        self.assertIn("testing_metric_contract_invalid", testing["unavailable_reasons"])
        with self.assertRaisesRegex(ValueError, "testing metric contract"):
            record_experiment_decision(
                self.conn,
                experiment_id,
                "promoted",
                "final-reviewer",
                "must reject invalid contract",
            )

    def test_old_rule_weeks_do_not_satisfy_testing_sample(self) -> None:
        experiment_id, _testing_rule_id = self.start_single_stock_test()
        for number, offset in enumerate((7, 14, 21, 28), start=1):
            day = (date(2026, 1, 5) + timedelta(days=offset)).isoformat()
            self.add_run(f"run-old-rule-{number}", day, None, rule_id="rules-1")

        evaluate_rule_evolution(self.conn, "2026-02-02", scoring_sha256="scoring-sha")

        metrics = json.loads(str(self.experiment()["metrics_json"]))
        self.assertEqual(0, metrics["testing"]["completed_weeks"])
        self.assertFalse(metrics["testing"]["promotion_eligible"])
        with self.assertRaisesRegex(ValueError, "promotion eligibility"):
            record_experiment_decision(
                self.conn, experiment_id, "promoted", "final-reviewer", "wrong rule"
            )

    def test_four_testing_weeks_without_violation_improvement_cannot_promote(self) -> None:
        experiment_id, testing_rule_id = self.start_single_stock_test()
        for number, offset in enumerate((7, 14, 21, 28), start=1):
            day = (date(2026, 1, 5) + timedelta(days=offset)).isoformat()
            self.add_run(
                f"run-no-improvement-{number}",
                day,
                "single_stock_hard_limit",
                rule_id=testing_rule_id,
            )

        evaluate_rule_evolution(self.conn, "2026-02-02", scoring_sha256="scoring-sha")

        metrics = json.loads(str(self.experiment()["metrics_json"]))
        self.assertEqual(4, metrics["testing"]["completed_weeks"])
        self.assertEqual("1", metrics["testing"]["target_violation_rate"])
        self.assertFalse(metrics["testing"]["promotion_eligible"])
        with self.assertRaisesRegex(ValueError, "promotion eligibility"):
            record_experiment_decision(
                self.conn,
                experiment_id,
                "promoted",
                "final-reviewer",
                "no improvement",
            )

    def test_qualifying_testing_improvement_can_promote_without_erasing_testing_approval(self) -> None:
        experiment_id, testing_rule_id = self.start_single_stock_test()
        for number, offset in enumerate((7, 14, 21, 28), start=1):
            day = (date(2026, 1, 5) + timedelta(days=offset)).isoformat()
            self.add_run(
                f"run-improved-{number}",
                day,
                None,
                rule_id=testing_rule_id,
                total_score="72",
                maximum_drawdown="-0.04",
                time_weighted_return="-0.01",
            )

        evaluate_rule_evolution(self.conn, "2026-02-02", scoring_sha256="scoring-sha")
        before = json.loads(str(self.experiment()["metrics_json"]))
        self.assertTrue(before["testing"]["promotion_eligible"])

        record_experiment_decision(
            self.conn,
            experiment_id,
            "promoted",
            "final-reviewer",
            "forward metrics qualified",
        )

        experiment = self.experiment()
        after = json.loads(str(experiment["metrics_json"]))
        self.assertEqual("promoted", experiment["lifecycle_status"])
        self.assertEqual(
            before["audit"]["testing_approval"],
            after["audit"]["testing_approval"],
        )
        self.assertEqual("final-reviewer", after["audit"]["final_decision"]["approved_by"])
        self.assertEqual("promoted", after["audit"]["final_decision"]["decision"])

    def test_testing_can_be_manually_rejected_without_claiming_promotion_success(self) -> None:
        experiment_id, _testing_rule_id = self.start_single_stock_test()

        record_experiment_decision(
            self.conn,
            experiment_id,
            "rejected",
            "final-reviewer",
            "proposal withdrawn",
        )

        experiment = self.experiment()
        self.assertEqual("rejected", experiment["lifecycle_status"])
        metrics = json.loads(str(experiment["metrics_json"]))
        self.assertEqual("rejected", metrics["audit"]["final_decision"]["decision"])

    def test_testing_and_promotion_are_manual_forward_only_and_leave_rules_unchanged(self) -> None:
        rules_path = Path(__file__).resolve().parents[1] / "config" / "rules-v1.json"
        before_hash = hashlib.sha256(rules_path.read_bytes()).hexdigest()
        before_mtime = rules_path.stat().st_mtime_ns
        experiment_id, testing_rule_id = self.start_single_stock_test()
        with self.assertRaisesRegex(ValueError, "promotion eligibility"):
            record_experiment_decision(
                self.conn, experiment_id, "promoted", "reviewer", "too soon"
            )
        for number, offset in enumerate((7, 14, 21, 28), start=1):
            day = (date(2026, 1, 5) + timedelta(days=offset)).isoformat()
            self.add_run(
                f"run-forward-test-{number}",
                day,
                None,
                rule_id=testing_rule_id,
                total_score="72",
                maximum_drawdown="-0.04",
                time_weighted_return="-0.01",
            )
        refresh = evaluate_rule_evolution(
            self.conn, "2026-02-02", scoring_sha256="scoring-sha"
        )
        self.assertEqual(1, refresh.testing_updated)
        record_experiment_decision(
            self.conn, experiment_id, "promoted", "reviewer", "forward P0 confirmed"
        )
        promoted = self.experiment()
        self.assertEqual("promoted", promoted["lifecycle_status"])
        self.assertEqual("promoted", promoted["decision"])

        again = evaluate_rule_evolution(
            self.conn, "2026-02-02", scoring_sha256="scoring-sha"
        )
        self.assertEqual(0, again.testing_updated)
        self.assertEqual("promoted", self.experiment()["lifecycle_status"])
        self.assertEqual(before_hash, hashlib.sha256(rules_path.read_bytes()).hexdigest())
        self.assertEqual(before_mtime, rules_path.stat().st_mtime_ns)

    def test_existing_p0_proposal_remains_frozen_when_new_event_has_no_proposal(self) -> None:
        self.add_run(
            "run-frozen-proposal",
            "2026-01-05",
            "single_stock_hard_limit",
            detail={
                "old_rule": {"single_stock_active_limit": "0.08"},
                "proposed_rule": {"single_stock_active_limit": "0.07"},
            },
        )
        evaluate_rule_evolution(self.conn, "2026-01-05")
        experiment_id = str(self.experiment()["experiment_id"])
        with patch(
            "investment_ledger.evolution._today", return_value=date(2026, 1, 6)
        ):
            start_experiment_testing(
                self.conn, experiment_id, "reviewer", "freeze proposal", "2026-01-12"
            )
        self.add_run(
            "run-later-no-proposal", "2026-01-12", "single_stock_hard_limit"
        )

        evaluate_rule_evolution(self.conn, "2026-01-12")

        experiment = self.experiment()
        self.assertEqual("testing", experiment["lifecycle_status"])
        self.assertEqual(
            {"single_stock_active_limit": "0.07"},
            json.loads(str(experiment["proposed_rule_json"])),
        )

    def test_lifecycle_validates_manual_fields_and_state_transitions(self) -> None:
        self.add_run("run-p0", "2026-01-05", "industry_chain_hard_limit")
        evaluate_rule_evolution(self.conn, "2026-01-05")
        experiment_id = str(self.experiment()["experiment_id"])

        for approver, note in (("", "note"), ("reviewer", "")):
            with self.subTest(approver=approver, note=note):
                with self.assertRaisesRegex(ValueError, "nonempty"):
                    start_experiment_testing(
                        self.conn, experiment_id, approver, note, "2026-01-12"
                    )
        with self.assertRaisesRegex(ValueError, "Testing"):
            record_experiment_decision(
                self.conn, experiment_id, "promoted", "reviewer", "not testing"
            )
        with self.assertRaisesRegex(ValueError, "promoted or rejected"):
            record_experiment_decision(
                self.conn, experiment_id, "paused", "reviewer", "invalid"
            )

    def test_evaluate_uses_database_sidecar_lock(self) -> None:
        self.add_run("run-locked", "2026-01-05", "late_entry")
        lock_path = self.root / "ledger.sqlite3.lock"
        ready_path = self.root / "lock-ready"
        script = "\n".join(
            (
                "from pathlib import Path",
                "import sys",
                "import time",
                "from investment_ledger.locks import exclusive_lock",
                "with exclusive_lock(Path(sys.argv[1]), 2):",
                "    Path(sys.argv[2]).write_text('ready')",
                "    time.sleep(0.5)",
            )
        )
        env = os.environ.copy()
        env["PYTHONPATH"] = str(Path(__file__).parents[1] / "src")
        process = subprocess.Popen(
            [sys.executable, "-c", script, str(lock_path), str(ready_path)],
            env=env,
        )
        deadline = time.monotonic() + 2
        while not ready_path.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(ready_path.exists())
        try:
            with patch(
                "investment_ledger.evolution._LOCK_TIMEOUT_SECONDS", 0.1, create=True
            ):
                with self.assertRaisesRegex(TimeoutError, "lock_timeout"):
                    evaluate_rule_evolution(self.conn, "2026-01-05")
        finally:
            try:
                process.wait(2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        self.assertEqual(0, process.returncode)
        self.assertEqual(
            0,
            self.conn.execute("SELECT COUNT(*) FROM rule_experiments").fetchone()[0],
        )

    def test_evaluate_rolls_back_all_patterns_when_a_later_write_fails(self) -> None:
        self.add_run("run-a", "2026-01-05", "late_entry")
        self.add_run("run-z", "2026-01-05", "revenge")
        with self.conn:
            self.conn.execute(
                "CREATE TEMP TRIGGER abort_z_experiment BEFORE INSERT ON rule_experiments "
                "WHEN NEW.rule_key = 'revenge:cash_buy' BEGIN "
                "SELECT RAISE(ABORT, 'forced evolution failure'); END"
            )

        with self.assertRaisesRegex(sqlite3.IntegrityError, "forced evolution failure"):
            evaluate_rule_evolution(self.conn, "2026-01-05")

        self.assertEqual(
            0,
            self.conn.execute("SELECT COUNT(*) FROM rule_experiments").fetchone()[0],
        )


if __name__ == "__main__":
    unittest.main()
