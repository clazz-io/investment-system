from __future__ import annotations

import json
import hashlib
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from investment_ledger.comparison import ComparisonRequest, run_comparison
from investment_ledger.comparison_models import CostModel
from investment_ledger.db import connect, initialize
from investment_ledger.risk import Rules
from investment_ledger.scoring import (
    load_scoring_config,
    score_week,
    time_weighted_return,
)


D = Decimal


def _canonical_manifest_hash(manifest: dict[str, object]) -> str:
    payload = dict(manifest)
    payload.pop("input_sha256", None)
    encoded = json.dumps(
        payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


RUBRIC = {
    "version": 1,
    "evidence_completeness_min": "0.80",
    "minimum_closed_trades_for_trade_stats": 10,
    "process": {
        "account_permission": "15",
        "portfolio_limits": "10",
        "four_gates_and_logic": "10",
        "exit_and_risk_plan": "10",
        "behavioral_discipline": "5",
    },
    "risk": {
        "cash_and_leverage": "10",
        "concentration": "10",
        "stress_and_open_risk": "5",
        "drawdown_response": "5",
    },
    "execution": {
        "plan_adherence": "8",
        "timing_protocol": "4",
        "feasibility_and_costs": "4",
        "debt_and_cash_flow": "4",
    },
    "caps": {
        "missing_pretrade_card_process": "25",
        "account_red_financing_total": "40",
        "any_red_violation_total": "60",
        "incomplete_daily_plan_total": "80",
    },
}


class ScoringTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "ledger.sqlite3"
        self.conn = connect(self.db_path)
        initialize(self.conn)
        self.config_path = self.root / "scoring.json"
        self._write_config(RUBRIC)
        self._seed_run()

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def _write_config(self, payload: object) -> None:
        self.config_path.write_text(json.dumps(payload), encoding="utf-8")

    def _seed_run(self) -> None:
        opening = {
            "snapshot": {"net_asset": "100", "cash": "100", "debt": "0"},
            "positions": [],
        }
        with self.conn:
            self.conn.execute(
                "INSERT INTO accounts(account_id, broker, created_at) "
                "VALUES('a1', 'fixture', '2026-08-01T00:00:00+00:00')"
            )
            self.conn.executemany(
                "INSERT INTO instruments(symbol, exchange, name) VALUES(?, ?, ?)",
                [("000001", "SZ", "Alpha"), ("000002", "SZ", "Beta")],
            )
            self.conn.execute(
                "INSERT INTO rule_versions(rule_id, rules_json, rules_sha256, created_at) "
                "VALUES('rule-1', '{}', 'rule-hash', '2026-08-01T00:00:00+00:00')"
            )
            self.conn.execute(
                "INSERT INTO universe_snapshots(snapshot_id, week_start, cutoff_ts, account_id, "
                "holdings_as_of, source_hashes_json, content_sha256, schema_version, "
                "verification_status, created_at) VALUES(" 
                "'universe-1', '2026-08-10', '2026-08-10T15:00:00+08:00', 'a1', "
                "'2026-08-10', '{}', 'universe-hash', '1', 'verified', "
                "'2026-08-10T15:00:00+08:00')"
            )
            self.conn.executemany(
                "INSERT INTO universe_members(snapshot_id, symbol, name, stage, source, eligible, "
                "classification_status) VALUES('universe-1', ?, ?, 'watch', 'fixture', 1, 'verified')",
                [("000001", "Alpha"), ("000002", "Beta")],
            )
            self.conn.execute(
                "INSERT INTO comparison_runs(run_id, account_id, date_from, date_to, "
                "opening_snapshot_date, opening_state_json, opening_state_sha256, "
                "universe_snapshot_id, rule_id, cost_model_json, input_sha256, sample_label, "
                "status, started_at, completed_at) VALUES(" 
                "'run-1', 'a1', '2026-08-11', '2026-08-12', '2026-08-10', ?, 'opening-hash', "
                "'universe-1', 'rule-1', ?, 'run-input-hash', 'forward', 'success', "
                "'2026-08-12T08:00:00+00:00', '2026-08-12T08:01:00+00:00')",
                (json.dumps(opening), json.dumps({"attribution_tolerance_cny": "1.00"})),
            )
            daily = {
                "actual": [("160", "50"), ("176", "0")],
                "filtered": [("155", "50"), ("165", "0")],
                "shadow": [("150", "50"), ("150", "0")],
                "hold": [("150", "50"), ("150", "0")],
            }
            for track, values in daily.items():
                for day, (nav, flow) in zip(("2026-08-11", "2026-08-12"), values):
                    self.conn.execute(
                        "INSERT INTO comparison_daily_portfolios(run_id, track, trade_date, cash, debt, "
                        "market_value, net_asset, external_flow, drawdown, complete, missing_data_json) "
                        "VALUES('run-1', ?, ?, ?, '0', '0', ?, ?, '0', 1, '[]')",
                        (track, day, nav, nav, flow),
                    )
            self.conn.execute(
                "INSERT INTO comparison_events(run_id, track, sequence_no, source_type, source_id, "
                "intent_source, decision_date, execution_date, symbol, action, requested_quantity, "
                "filled_quantity, requested_weight, fill_price, gross_amount, commission, stamp_duty, "
                "fees, slippage, execution_status, reason_codes_json, detail_json) VALUES(" 
                "'run-1', 'actual', 1, 'trade', 'trade-1', 'broker_execution', NULL, '2026-08-11', "
                "'000001', 'financing_buy', '10', '10', NULL, '10', '100', '1', '0', '1', '0', "
                "'filled', '[\"account_red_buy\", \"account_red_financing\"]', '{}')"
            )
            self.conn.execute(
                "INSERT INTO comparison_events(run_id, track, sequence_no, source_type, source_id, "
                "intent_source, decision_date, execution_date, symbol, action, requested_quantity, "
                "filled_quantity, fill_price, gross_amount, commission, stamp_duty, fees, slippage, "
                "execution_status, reason_codes_json, detail_json) VALUES(" 
                "'run-1', 'shadow', 1, 'decision_order', 'shadow-order', 'execution-derived-intent', "
                "NULL, '2026-08-11', '000002', 'buy', '10', '10', '10', '100', '0', '0', '0', '0', "
                "'filled', '[\"execution_derived_intent_limitation\"]', '{}')"
            )
            self._insert_evidence("actual", "account_permission", "red")
            self._insert_evidence("actual", "portfolio_limits", "pass")
            self._insert_evidence("actual", "four_gates_and_logic", "pass")
            self._insert_evidence("actual", "cash_and_leverage", "red")
            self._insert_evidence("shadow", "account_permission", "pass")
            self._store_fixture_manifest("run-1", "run-input-hash")

    def _insert_evidence(self, track: str, signal: str, status: str) -> None:
        batch_id = f"batch-{track}"
        order_id = f"order-{track}"
        existing = self.conn.execute(
            "SELECT 1 FROM decision_batches WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        if existing is None:
            intent = "pretrade-plan" if track == "actual" else "execution-derived-intent"
            self.conn.execute(
                "INSERT INTO decision_batches(batch_id, as_of_date, cutoff_ts, execution_cutoff_ts, "
                "next_session_date, universe_snapshot_id, rule_id, intent_source, generation_json, "
                "input_sha256, output_sha256, schema_version, verification_status, status, created_at) "
                "VALUES(?, '2026-08-10', '2026-08-10T15:00:00+08:00', "
                "'2026-08-11T09:15:00+08:00', '2026-08-11', 'universe-1', 'rule-1', ?, "
                "?, ?, ?, '1', 'verified', 'ready', '2026-08-10T15:00:00+08:00')",
                (batch_id, intent, json.dumps({"tracks": [track]}), f"in-{track}", f"out-{track}"),
            )
            self.conn.execute(
                "INSERT INTO decision_active_slots(as_of_date, track, batch_id) VALUES('2026-08-10', ?, ?)",
                (track, batch_id),
            )
            self.conn.execute(
                "INSERT INTO decision_orders(decision_id, batch_id, track, sequence_no, symbol, action, "
                "trade_type, permission, target_weight, max_weight, risk_budget_r, stress_stop_price, "
                "max_open_gap_pct, logic_invalidation, valid_from, valid_until, reason_codes_json, "
                "evidence_snapshot_ids_json, verification_status) VALUES(" 
                "?, ?, ?, 1, '000001', 'buy', 'swing', 'allowed', '0.05', '0.08', '0.004', "
                "'9', '0.03', 'thesis invalidated', '2026-08-11', '2026-08-12', "
                "'[\"within_position_limit\"]', '[]', 'verified')",
                (order_id, batch_id, track),
            )
        snapshot_id = f"evidence-{track}-{signal}"
        self.conn.execute(
            "INSERT INTO decision_snapshots(snapshot_id, as_of_date, available_at, scope_type, "
            "scope_id, signal_type, payload_json, verification_status, source) VALUES(" 
            "?, '2026-08-10', '2026-08-10T14:00:00+08:00', 'account', 'a1', ?, ?, "
            "'verified', 'fixture')",
            (snapshot_id, signal, json.dumps({"status": status})),
        )
        row = self.conn.execute(
            "SELECT evidence_snapshot_ids_json FROM decision_orders WHERE decision_id = ?", (order_id,)
        ).fetchone()
        evidence_ids = json.loads(row[0])
        evidence_ids.append(snapshot_id)
        self.conn.execute(
            "UPDATE decision_orders SET evidence_snapshot_ids_json = ? WHERE decision_id = ?",
            (json.dumps(evidence_ids), order_id),
        )

    def _manifest_batch(self, track: str, day: str) -> dict[str, object] | None:
        batch = self.conn.execute(
            "SELECT * FROM decision_batches WHERE batch_id = ?", (f"batch-{track}",)
        ).fetchone()
        if batch is None:
            return None
        orders = self.conn.execute(
            "SELECT * FROM decision_orders WHERE batch_id = ? AND valid_from <= ? "
            "AND valid_until >= ? ORDER BY sequence_no",
            (batch["batch_id"], day, day),
        ).fetchall()
        frozen_orders: list[dict[str, object]] = []
        evidence_ids: set[str] = set()
        for order in orders:
            reason_codes = json.loads(order["reason_codes_json"])
            snapshot_ids = json.loads(order["evidence_snapshot_ids_json"])
            evidence_ids.update(snapshot_ids)
            frozen_orders.append({
                "decision_id": order["decision_id"],
                "batch_id": order["batch_id"],
                "track": order["track"],
                "sequence_no": order["sequence_no"],
                "symbol": order["symbol"],
                "action": order["action"],
                "trade_type": order["trade_type"],
                "permission": order["permission"],
                "target_weight": order["target_weight"],
                "max_weight": order["max_weight"],
                "risk_budget_r": order["risk_budget_r"],
                "stress_stop_price": order["stress_stop_price"],
                "max_open_gap_pct": order["max_open_gap_pct"],
                "logic_invalidation_present": bool(order["logic_invalidation"]),
                "valid_from": order["valid_from"],
                "valid_until": order["valid_until"],
                "verification_status": order["verification_status"],
                "reason_codes": reason_codes,
                "evidence_snapshot_ids": snapshot_ids,
            })
        frozen_evidence: list[dict[str, object]] = []
        for snapshot_id in sorted(evidence_ids):
            row = self.conn.execute(
                "SELECT * FROM decision_snapshots WHERE snapshot_id = ?", (snapshot_id,)
            ).fetchone()
            if row is not None:
                payload = json.loads(row["payload_json"])
                scoring: dict[str, object] = {}
                if isinstance(payload.get("status"), str):
                    scoring["status"] = payload["status"]
                if isinstance(payload.get("subchecks"), dict):
                    scoring["subchecks"] = payload["subchecks"]
                item = {
                    "snapshot_id": row["snapshot_id"],
                    "as_of_date": row["as_of_date"],
                    "available_at": row["available_at"],
                    "signal_type": row["signal_type"],
                    "verification_status": row["verification_status"],
                    "scoring": scoring,
                    "payload_sha256": f"payload-{row['snapshot_id']}",
                    "source_sha256": f"source-{row['snapshot_id']}",
                }
                frozen_evidence.append(item)
        return {
            "batch_id": batch["batch_id"],
            "as_of_date": batch["as_of_date"],
            "cutoff_ts": batch["cutoff_ts"],
            "execution_cutoff_ts": batch["execution_cutoff_ts"],
            "next_session_date": batch["next_session_date"],
            "intent_source": batch["intent_source"],
            "verification_status": batch["verification_status"],
            "status": batch["status"],
            "orders": frozen_orders,
            "evidence": frozen_evidence,
        }

    def _store_manifest(
        self,
        run_id: str,
        input_sha256: str,
        manifest: dict[str, object],
        *,
        sequence_no: int | None = None,
    ) -> None:
        detail = dict(manifest)
        detail["input_sha256"] = input_sha256
        if sequence_no is None:
            sequence_no = self.conn.execute(
                "SELECT COALESCE(MAX(sequence_no), 0) + 1 FROM comparison_events "
                "WHERE run_id = ? AND track = 'actual'",
                (run_id,),
            ).fetchone()[0]
        self.conn.execute(
            "INSERT INTO comparison_events(run_id, track, sequence_no, source_type, source_id, "
            "intent_source, action, execution_status, reason_codes_json, detail_json) "
            "VALUES(?, 'actual', ?, 'scoring_manifest', ?, 'comparison_manifest', "
            "'scoring_manifest', 'filled', '[]', ?)",
            (
                run_id,
                sequence_no,
                _canonical_manifest_hash(detail),
                json.dumps(detail, sort_keys=True),
            ),
        )

    def _store_fixture_manifest(self, run_id: str, input_sha256: str) -> None:
        days = ("2026-08-11", "2026-08-12")
        bars = {
            day: {
                symbol: {
                    "symbol": symbol,
                    "trade_date": day,
                    "adjustment": "raw",
                    "open": "10",
                    "high": "10",
                    "low": "10",
                    "close": "10",
                    "volume": "1000",
                    "previous_trade_date": None if day == days[0] else days[0],
                    "previous_close": None if day == days[0] else "10",
                }
                for symbol in ("000001", "000002")
            }
            for day in days
        }
        manifest = {
            "manifest_version": 2,
            "trading_dates": list(days),
            "attribution_tolerance_cny": "1.00",
            "benchmark_symbols": ["000001", "000002"],
            "plans": {
                day: {
                    "actual": self._manifest_batch("actual", day),
                    "filtered": None,
                    "shadow": self._manifest_batch("shadow", day),
                }
                for day in days
            },
            "price_adjustments": {"000001": "raw", "000002": "raw"},
            "price_bars": bars,
        }
        self._store_manifest(run_id, input_sha256, manifest)

    def _load_manifest(self, run_id: str = "run-1") -> dict[str, object]:
        row = self.conn.execute(
            "SELECT detail_json FROM comparison_events WHERE run_id = ? "
            "AND source_type = 'scoring_manifest'",
            (run_id,),
        ).fetchone()
        return json.loads(row["detail_json"])

    def _replace_manifest(
        self,
        manifest: dict[str, object],
        run_id: str = "run-1",
        *,
        rehash: bool = True,
    ) -> None:
        self.conn.execute(
            "UPDATE comparison_events SET detail_json = ?, source_id = CASE WHEN ? THEN ? ELSE source_id END "
            "WHERE run_id = ? "
            "AND source_type = 'scoring_manifest'",
            (
                json.dumps(manifest, sort_keys=True),
                int(rehash),
                _canonical_manifest_hash(manifest),
                run_id,
            ),
        )

    def test_twr_exact_external_deposit_example(self) -> None:
        self.assertEqual(
            D("0.21"),
            time_weighted_return(D("100"), [(D("160"), D("50")), (D("176"), D("0"))]),
        )
        self.assertIsNone(time_weighted_return(D("100"), [(None, D("0"))]))

    def test_strict_config_rejects_unknown_boolean_nonpositive_and_wrong_sums(self) -> None:
        self.assertEqual(D("50"), sum(load_scoring_config(self.config_path).process.values()))
        mutations = []
        unknown = dict(RUBRIC, surprise="1")
        mutations.append(unknown)
        boolean = dict(RUBRIC, version=True)
        mutations.append(boolean)
        nonpositive = json.loads(json.dumps(RUBRIC))
        nonpositive["risk"]["concentration"] = "0"
        mutations.append(nonpositive)
        wrong_sum = json.loads(json.dumps(RUBRIC))
        wrong_sum["execution"]["plan_adherence"] = "9"
        mutations.append(wrong_sum)
        for index, payload in enumerate(mutations):
            with self.subTest(index=index):
                self._write_config(payload)
                with self.assertRaises(ValueError):
                    load_scoring_config(self.config_path)

    def test_profit_does_not_rescue_account_red_violation(self) -> None:
        cards = score_week(self.conn, "run-1", self.config_path)

        actual = cards["actual"]
        self.assertEqual(D("0.21"), actual.performance["time_weighted_return"])
        self.assertEqual(D("0"), actual.components["process"]["account_permission"]["score"])
        self.assertLessEqual(actual.total_score, D("40"))
        self.assertIn("account_red_financing_total", actual.components["applied_caps"])

    def test_missing_plan_caps_process_and_derived_intent_loses_plan_points(self) -> None:
        with self.conn:
            manifest = self._load_manifest()
            for day in manifest["trading_dates"]:
                manifest["plans"][day]["actual"] = None
            self._replace_manifest(manifest)
        cards = score_week(self.conn, "run-1", self.config_path)

        actual = cards["actual"]
        shadow = cards["shadow"]
        self.assertLessEqual(actual.process_score, D("25"))
        self.assertLess(
            shadow.components["execution"]["plan_adherence"]["score"], D("8")
        )
        self.assertEqual(D("0"), shadow.components["execution"]["timing_protocol"]["score"])

    def test_execution_derived_intent_cannot_claim_plan_adherence_evidence(self) -> None:
        component = score_week(
            self.conn, "run-1", self.config_path
        )["shadow"].components["execution"]["plan_adherence"]

        self.assertEqual(D("0"), component["score"])
        for subcheck in component["subchecks"].values():
            self.assertEqual("failed", subcheck["status"])
            self.assertFalse(subcheck["evidence_present"])
            self.assertEqual(("execution-derived-intent",), subcheck["sources"])

    def test_comparability_requires_both_evidence_ratios(self) -> None:
        cards = score_week(self.conn, "run-1", self.config_path)

        self.assertLess(cards["shadow"].evidence_completeness, D("0.80"))
        self.assertFalse(cards["actual"].comparable)
        self.assertFalse(cards["shadow"].comparable)

    def test_filtered_and_hold_have_performance_but_no_discipline_score(self) -> None:
        cards = score_week(self.conn, "run-1", self.config_path)

        for track in ("filtered", "hold"):
            with self.subTest(track=track):
                self.assertIsNone(cards[track].process_score)
                self.assertIsNone(cards[track].total_score)
                self.assertTrue(cards[track].performance["available"])
                self.assertEqual("forward", cards[track].performance["sample_label"])

    def test_incomplete_calendar_keeps_scoreable_violation_but_disables_return(self) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE comparison_daily_portfolios SET net_asset = NULL, complete = 0, "
                "missing_data_json = '[\"missing_close:000001\"]' "
                "WHERE run_id = 'run-1' AND track = 'actual' AND trade_date = '2026-08-12'"
            )
        actual = score_week(self.conn, "run-1", self.config_path)["actual"]

        self.assertFalse(actual.performance["available"])
        self.assertIsNone(actual.performance["time_weighted_return"])
        self.assertEqual(D("0"), actual.components["process"]["account_permission"]["score"])

    def test_small_sample_trade_and_downside_statistics_are_null(self) -> None:
        performance = score_week(self.conn, "run-1", self.config_path)["actual"].performance

        self.assertIsNone(performance["downside_volatility"])
        self.assertIsNone(performance["win_rate"])
        self.assertIsNone(performance["profit_factor"])
        self.assertIsNone(performance["average_holding_period"])

    def test_unknown_cost_sells_do_not_reach_the_closed_trade_threshold(self) -> None:
        with self.conn:
            for index in range(10):
                self.conn.execute(
                    "INSERT INTO comparison_events(run_id, track, sequence_no, source_type, source_id, "
                    "intent_source, execution_date, symbol, action, requested_quantity, filled_quantity, "
                    "fill_price, gross_amount, commission, stamp_duty, fees, slippage, execution_status, "
                    "reason_codes_json, detail_json) VALUES(" 
                    "'run-1', 'actual', ?, 'trade', ?, 'broker_execution', '2026-08-11', '000001', "
                    "'cash_sell', '-1', '-1', '10', '10', '0', '0', '0', '0', 'filled', '[]', ?)",
                    (
                        10 + index,
                        f"unknown-cost-sell-{index}",
                        json.dumps({
                            "holding_days": "5",
                            "holding_days_status": "derived_from_frozen_lots",
                            "net_proceeds": "10",
                        }),
                    ),
                )

        performance = score_week(
            self.conn, "run-1", self.config_path
        )["actual"].performance

        self.assertEqual(0, performance["closed_trades"])
        self.assertFalse(performance["trade_stats_available"])
        self.assertIsNone(performance["win_rate"])
        self.assertIsNone(performance["profit_factor"])
        self.assertTrue(performance["holding_period_available"])
        self.assertEqual(D("5"), performance["average_holding_period"])

    def test_attribution_preserves_residual_and_reconciles_arithmetically(self) -> None:
        card = score_week(self.conn, "run-1", self.config_path)["actual"]
        attribution = card.performance["attribution"]

        components = sum(
            (D(value) for value in attribution["components"].values()), start=D("0")
        )
        self.assertLessEqual(
            abs(components + D(attribution["residual"]) - D(attribution["active_excess_pnl"])),
            D("1.00"),
        )
        self.assertIn("complete", attribution)

    def test_identical_config_is_idempotent_and_mutation_creates_new_versions(self) -> None:
        first = score_week(self.conn, "run-1", self.config_path)
        repeated = score_week(self.conn, "run-1", self.config_path)
        self.assertEqual(first["actual"].scorecard_id, repeated["actual"].scorecard_id)
        self.assertEqual(first["actual"].components, repeated["actual"].components)
        self.assertEqual(first["actual"].performance, repeated["actual"].performance)
        self.assertEqual(
            4,
            self.conn.execute("SELECT COUNT(*) FROM weekly_scorecards").fetchone()[0],
        )

        changed = json.loads(json.dumps(RUBRIC))
        changed["caps"]["incomplete_daily_plan_total"] = "79"
        self._write_config(changed)
        second = score_week(self.conn, "run-1", self.config_path)

        self.assertNotEqual(first["actual"].scorecard_id, second["actual"].scorecard_id)
        self.assertEqual(
            8,
            self.conn.execute("SELECT COUNT(*) FROM weekly_scorecards").fetchone()[0],
        )

    def test_first_score_uses_frozen_manifest_after_current_inputs_mutate(self) -> None:
        frozen = self._load_manifest()
        with self.conn:
            self.conn.execute("DELETE FROM decision_active_slots")
            self.conn.execute(
                "UPDATE decision_orders SET verification_status = 'unverified', "
                "reason_codes_json = '[\"position_limit\"]'"
            )
            self.conn.execute(
                "UPDATE decision_snapshots SET verification_status = 'unverified', "
                "payload_json = '{\"status\":\"red\"}'"
            )
            self.conn.execute(
                "INSERT INTO market_prices(symbol, trade_date, open, high, low, close, adjustment, source) "
                "VALUES('000001', '2026-08-11', '999', '999', '999', '999', 'qfq', 'conflict')"
            )

        actual = score_week(self.conn, "run-1", self.config_path)["actual"]

        self.assertTrue(actual.components["daily_plan_complete"])
        self.assertEqual(
            D("10"), actual.components["process"]["portfolio_limits"]["score"]
        )
        self.assertEqual(frozen["plans"]["2026-08-11"]["actual"]["batch_id"], "batch-actual")

    def test_stored_scorecard_is_unchanged_after_live_inputs_mutate(self) -> None:
        first = score_week(self.conn, "run-1", self.config_path)["actual"]
        with self.conn:
            self.conn.execute("DELETE FROM decision_active_slots")
            self.conn.execute("DELETE FROM decision_snapshots")
            self.conn.execute(
                "INSERT INTO market_prices(symbol, trade_date, open, high, low, close, adjustment, source) "
                "VALUES('000001', '2026-08-11', '777', '777', '777', '777', 'qfq', 'conflict')"
            )

        repeated = score_week(self.conn, "run-1", self.config_path)["actual"]

        self.assertEqual(first.scorecard_id, repeated.scorecard_id)
        self.assertEqual(first.components, repeated.components)
        self.assertEqual(first.performance, repeated.performance)

    def test_cached_score_revalidates_manifest_payload_source_and_run_input(self) -> None:
        score_week(self.conn, "run-1", self.config_path)
        original_manifest = self._load_manifest()
        original_source = self.conn.execute(
            "SELECT source_id FROM comparison_events WHERE run_id = 'run-1' "
            "AND source_type = 'scoring_manifest'"
        ).fetchone()["source_id"]

        cases = (
            ("payload", "scoring_manifest_hash_mismatch"),
            ("source", "scoring_manifest_hash_mismatch"),
            ("run_input", "scoring_manifest_input_mismatch"),
        )
        for mutation, reason in cases:
            with self.subTest(mutation=mutation):
                with self.conn:
                    if mutation == "payload":
                        manifest = json.loads(json.dumps(original_manifest))
                        manifest["week_start"] = "tampered"
                        self._replace_manifest(manifest, rehash=False)
                    elif mutation == "source":
                        self.conn.execute(
                            "UPDATE comparison_events SET source_id = 'tampered-source' "
                            "WHERE run_id = 'run-1' AND source_type = 'scoring_manifest'"
                        )
                    else:
                        self.conn.execute(
                            "UPDATE comparison_runs SET input_sha256 = 'tampered-input' "
                            "WHERE run_id = 'run-1'"
                        )

                with self.assertRaisesRegex(ValueError, reason):
                    score_week(self.conn, "run-1", self.config_path)

                with self.conn:
                    self.conn.execute(
                        "UPDATE comparison_events SET detail_json = ?, source_id = ? "
                        "WHERE run_id = 'run-1' AND source_type = 'scoring_manifest'",
                        (json.dumps(original_manifest, sort_keys=True), original_source),
                    )
                    self.conn.execute(
                        "UPDATE comparison_runs SET input_sha256 = 'run-input-hash' "
                        "WHERE run_id = 'run-1'"
                    )

    def test_unverified_zero_and_nonzero_plans_cannot_score_or_cover_calendar(self) -> None:
        base_manifest = self._load_manifest()
        for mode in ("zero", "nonzero"):
            with self.subTest(mode=mode):
                manifest = json.loads(json.dumps(base_manifest))
                for day in manifest["trading_dates"]:
                    plan = manifest["plans"][day]["actual"]
                    plan["verification_status"] = "unverified"
                    if mode == "zero":
                        plan["orders"] = []
                        plan["evidence"] = []
                    else:
                        for order in plan["orders"]:
                            order["verification_status"] = "unverified"
                with self.conn:
                    self._replace_manifest(manifest)
                actual = score_week(self.conn, "run-1", self.config_path)["actual"]
                self.assertFalse(actual.components["daily_plan_complete"])
                self.assertEqual(
                    D("0"), actual.components["execution"]["plan_adherence"]["score"]
                )
                self.assertFalse(
                    actual.components["execution"]["plan_adherence"]["subchecks"]
                    ["verified_plan"]["evidence_present"]
                )
                with self.conn:
                    self.conn.execute("DELETE FROM weekly_scorecards")

    def test_component_scores_three_of_four_available_subchecks_proportionally(self) -> None:
        manifest = self._load_manifest()
        for day in manifest["trading_dates"]:
            plan = manifest["plans"][day]["actual"]
            for evidence in plan["evidence"]:
                if evidence["signal_type"] == "account_permission":
                    evidence["scoring"] = {
                        "subchecks": {
                            "account_gate": "pass",
                            "cash_gate": "pass",
                            "debt_gate": "pass",
                            "market_gate": "red",
                        }
                    }
            plan["orders"][0]["reason_codes"] = ["within_position_limit"]
        with self.conn:
            self.conn.execute(
                "UPDATE comparison_events SET reason_codes_json = '[]', action = 'buy' "
                "WHERE run_id = 'run-1' AND source_type = 'trade'"
            )
            self._replace_manifest(manifest)

        component = score_week(
            self.conn, "run-1", self.config_path
        )["actual"].components["process"]["account_permission"]

        self.assertEqual(D("11.25"), component["score"])
        self.assertEqual(3, component["passed_checks"])
        self.assertEqual(4, component["available_checks"])
        self.assertEqual("failed", component["subchecks"]["market_gate"]["status"])

    def test_complete_sell_and_buy_attribution_reconciles_inside_tolerance(self) -> None:
        opening = {
            "snapshot": {"net_asset": "200", "cash": "100", "debt": "0"},
            "positions": [
                {"symbol": "000001", "quantity": "10", "market_price": "10", "market_value": "100"}
            ],
        }
        with self.conn:
            self.conn.execute(
                "INSERT INTO comparison_runs(run_id, account_id, date_from, date_to, opening_snapshot_date, "
                "opening_state_json, opening_state_sha256, universe_snapshot_id, rule_id, cost_model_json, "
                "input_sha256, sample_label, status, started_at, completed_at) VALUES(" 
                "'run-attribution', 'a1', '2026-08-13', '2026-08-13', '2026-08-12', ?, 'attr-opening', "
                "'universe-1', 'rule-1', '{\"attribution_tolerance_cny\":\"0.25\"}', "
                "'attr-input', 'backfill_unverified', 'success', "
                "'2026-08-13T08:00:00+00:00', '2026-08-13T08:01:00+00:00')",
                (json.dumps(opening),),
            )
            self.conn.executemany(
                "INSERT INTO market_prices(symbol, trade_date, open, high, low, close, adjustment, source) "
                "VALUES(?, '2026-08-13', ?, ?, ?, ?, 'raw', 'fixture')",
                [
                    ("000001", "10", "10", "9", "9"),
                    ("000002", "10", "11", "10", "11"),
                ],
            )
            navs = {"actual": "210.2", "filtered": "190", "shadow": "190", "hold": "190"}
            for track, nav in navs.items():
                self.conn.execute(
                    "INSERT INTO comparison_daily_portfolios(run_id, track, trade_date, cash, debt, "
                    "market_value, net_asset, external_flow, complete, missing_data_json) "
                    "VALUES('run-attribution', ?, '2026-08-13', '100', '0', ?, ?, '0', 1, '[]')",
                    (track, str(D(nav) - D("100")), nav),
                )
            self.conn.execute(
                "INSERT INTO comparison_daily_positions(run_id, track, trade_date, symbol, quantity, "
                "average_cost, market_price, market_value, complete) VALUES(" 
                "'run-attribution', 'actual', '2026-08-13', '000002', '10', '10', '11', '110', 1)"
            )
            for track in ("filtered", "shadow", "hold"):
                self.conn.execute(
                    "INSERT INTO comparison_daily_positions(run_id, track, trade_date, symbol, quantity, "
                    "average_cost, market_price, market_value, complete) VALUES(" 
                    "'run-attribution', ?, '2026-08-13', '000001', '10', '10', '9', '90', 1)",
                    (track,),
                )
            for sequence, symbol, action in ((1, "000001", "sell"), (2, "000002", "buy")):
                self.conn.execute(
                    "INSERT INTO comparison_events(run_id, track, sequence_no, source_type, source_id, "
                    "intent_source, execution_date, symbol, action, requested_quantity, filled_quantity, "
                    "fill_price, gross_amount, commission, stamp_duty, fees, slippage, execution_status, "
                    "reason_codes_json, detail_json) VALUES(" 
                    "'run-attribution', 'actual', ?, 'trade', ?, 'broker_execution', '2026-08-13', ?, ?, "
                    "'10', '10', '10', '100', '0', '0', '0', '0', 'filled', '[]', '{}')",
                    (sequence, f"attr-{action}", symbol, action),
                )
            manifest = {
                "manifest_version": 2,
                "trading_dates": ["2026-08-13"],
                "attribution_tolerance_cny": "0.25",
                "benchmark_symbols": ["000001", "000002"],
                "plans": {
                    "2026-08-13": {"actual": None, "filtered": None, "shadow": None}
                },
                "price_adjustments": {"000001": "raw", "000002": "raw"},
                "price_bars": {
                    "2026-08-13": {
                        "000001": {
                            "symbol": "000001", "trade_date": "2026-08-13",
                            "adjustment": "raw", "open": "10", "high": "10",
                            "low": "9", "close": "9", "volume": None,
                            "previous_trade_date": None, "previous_close": "10",
                        },
                        "000002": {
                            "symbol": "000002", "trade_date": "2026-08-13",
                            "adjustment": "raw", "open": "10", "high": "11",
                            "low": "10", "close": "11", "volume": None,
                            "previous_trade_date": None, "previous_close": None,
                        },
                    }
                },
            }
            self._store_manifest("run-attribution", "attr-input", manifest)
            self.conn.execute(
                "UPDATE market_prices SET open = '500', close = '500' "
                "WHERE trade_date = '2026-08-13'"
            )

        attribution = score_week(
            self.conn, "run-attribution", self.config_path
        )["actual"].performance["attribution"]

        self.assertTrue(attribution["complete"])
        self.assertEqual(D("10"), attribution["components"]["source_sale_timing"])
        self.assertEqual(D("10"), attribution["components"]["security_selection"])
        self.assertEqual(D("0.2"), attribution["residual"])
        self.assertEqual(D("0.25"), attribution["tolerance_cny"])
        self.assertEqual("backfill_unverified", score_week(
            self.conn, "run-attribution", self.config_path
        )["actual"].performance["sample_label"])

    def test_attribution_keeps_carried_exposure_in_its_origin_category(self) -> None:
        days = ("2026-08-13", "2026-08-14")
        opening = {
            "snapshot": {"net_asset": "300", "cash": "100", "debt": "0"},
            "positions": [
                {"symbol": "000001", "quantity": "10", "market_price": "10", "market_value": "100"},
                {"symbol": "000002", "quantity": "10", "market_price": "10", "market_value": "100"},
            ],
        }
        quantities = {
            "actual": {"000001": D("5"), "000002": D("15"), "000003": D("10")},
            "filtered": {"000001": D("10"), "000002": D("10")},
            "shadow": {"000001": D("10"), "000002": D("10")},
            "hold": {"000001": D("10"), "000002": D("10")},
        }
        with self.conn:
            self.conn.execute(
                "INSERT INTO instruments(symbol, exchange, name) "
                "VALUES('000003', 'SZ', 'Gamma')"
            )
            self.conn.execute(
                "INSERT INTO comparison_runs(run_id, account_id, date_from, date_to, opening_snapshot_date, "
                "opening_state_json, opening_state_sha256, universe_snapshot_id, rule_id, cost_model_json, "
                "input_sha256, sample_label, status, started_at, completed_at) VALUES(" 
                "'run-origin-attribution', 'a1', '2026-08-13', '2026-08-14', '2026-08-12', ?, "
                "'origin-opening', 'universe-1', 'rule-1', "
                "'{\"attribution_tolerance_cny\":\"0.01\"}', 'origin-input', 'forward', 'success', "
                "'2026-08-14T08:00:00+00:00', '2026-08-14T08:01:00+00:00')",
                (json.dumps(opening),),
            )
            for day, close in zip(days, (D("11"), D("12"))):
                for track, track_quantities in quantities.items():
                    market_value = sum(
                        (quantity * close for quantity in track_quantities.values()), start=D("0")
                    )
                    cash = D("0") if track == "actual" else D("100")
                    self.conn.execute(
                        "INSERT INTO comparison_daily_portfolios(run_id, track, trade_date, cash, debt, "
                        "market_value, net_asset, external_flow, complete, missing_data_json) "
                        "VALUES('run-origin-attribution', ?, ?, ?, '0', ?, ?, '0', 1, '[]')",
                        (track, day, str(cash), str(market_value), str(cash + market_value)),
                    )
                    for symbol, quantity in track_quantities.items():
                        self.conn.execute(
                            "INSERT INTO comparison_daily_positions(run_id, track, trade_date, symbol, "
                            "quantity, average_cost, market_price, market_value, complete) "
                            "VALUES('run-origin-attribution', ?, ?, ?, ?, '10', ?, ?, 1)",
                            (
                                track, day, symbol, str(quantity), str(close),
                                str(quantity * close),
                            ),
                        )
            price_bars = {}
            for index, day in enumerate(days):
                open_price = D("10") if index == 0 else D("11")
                close_price = D("11") if index == 0 else D("12")
                previous_close = D("10") if index == 0 else D("11")
                price_bars[day] = {
                    symbol: {
                        "symbol": symbol,
                        "trade_date": day,
                        "adjustment": "raw",
                        "open": str(open_price),
                        "close": str(close_price),
                        "previous_close": str(previous_close),
                    }
                    for symbol in ("000001", "000002", "000003")
                }
            manifest = {
                "manifest_version": 2,
                "trading_dates": list(days),
                "attribution_tolerance_cny": "0.01",
                "benchmark_symbols": ["000001"],
                "plans": {
                    day: {"actual": None, "filtered": None, "shadow": None}
                    for day in days
                },
                "price_adjustments": {
                    "000001": "raw", "000002": "raw", "000003": "raw"
                },
                "price_bars": price_bars,
            }
            self._store_manifest(
                "run-origin-attribution", "origin-input", manifest
            )

        attribution = score_week(
            self.conn, "run-origin-attribution", self.config_path
        )["actual"].performance["attribution"]

        self.assertTrue(attribution["complete"])
        self.assertEqual(D("-10"), attribution["components"]["source_sale_timing"])
        self.assertEqual(D("10"), attribution["components"]["position_size"])
        self.assertEqual(D("20"), attribution["components"]["target_buy_timing"])
        self.assertEqual(D("0"), attribution["components"]["security_selection"])
        self.assertEqual(D("0"), attribution["residual"])

    def test_ten_production_path_sells_unlock_realized_trade_statistics(self) -> None:
        rules = Rules.default()
        symbols = [f"10{index:04d}" for index in range(10)]
        with self.conn:
            self.conn.execute(
                "INSERT OR IGNORE INTO rule_versions(rule_id, rules_json, rules_sha256, created_at) "
                "VALUES(?, ?, ?, '2026-08-01T00:00:00+00:00')",
                (rules.rule_id, json.dumps(rules.to_dict(), sort_keys=True), rules.content_sha256),
            )
            self.conn.execute(
                "INSERT INTO accounts(account_id, broker, created_at) "
                "VALUES('a2', 'fixture', '2026-08-01T00:00:00+00:00')"
            )
            self.conn.executemany(
                "INSERT INTO instruments(symbol, exchange, name) VALUES(?, 'SZ', ?)",
                [(symbol, f"Stock {index}") for index, symbol in enumerate(symbols)],
            )
            self.conn.execute(
                "INSERT INTO account_snapshots(account_id, as_of_date, net_asset, cash, debt, "
                "stock_market_value, verification_status, verification_reasons_json, reconciliation_tolerance) "
                "VALUES('a2', '2026-08-17', '11000', '1000', '0', '10000', 'verified', '[]', '1')"
            )
            self.conn.executemany(
                "INSERT INTO account_snapshot_positions(account_id, as_of_date, symbol, name, quantity, "
                "available_quantity, average_cost, market_price, market_value, verification_status) "
                "VALUES('a2', '2026-08-17', ?, ?, '100', '100', '10', '10', '1000', 'verified')",
                [(symbol, f"Stock {index}") for index, symbol in enumerate(symbols)],
            )
            self.conn.execute(
                "INSERT INTO account_snapshots(account_id, as_of_date, net_asset, cash, debt, "
                "stock_market_value, verification_status, verification_reasons_json, reconciliation_tolerance) "
                "VALUES('a2', '2026-08-18', '11000', '11000', '0', '0', 'verified', '[]', '1')"
            )
            self.conn.execute(
                "INSERT INTO universe_snapshots(snapshot_id, week_start, cutoff_ts, account_id, "
                "holdings_as_of, source_hashes_json, content_sha256, schema_version, verification_status, created_at) "
                "VALUES('universe-2', '2026-08-17', '2026-08-17T15:00:00+08:00', 'a2', "
                "'2026-08-17', '{}', 'universe-hash-2', '1', 'verified', '2026-08-17T15:00:00+08:00')"
            )
            self.conn.executemany(
                "INSERT INTO universe_members(snapshot_id, symbol, name, stage, source, eligible, "
                "classification_status) VALUES('universe-2', ?, ?, 'holding', 'fixture', 1, 'verified')",
                [(symbol, f"Stock {index}") for index, symbol in enumerate(symbols)],
            )
            self.conn.executemany(
                "INSERT INTO market_prices(symbol, trade_date, open, high, low, close, volume, adjustment, source) "
                "VALUES(?, '2026-08-18', '10', '10', '10', '10', '10000', 'raw', 'fixture')",
                [(symbol,) for symbol in symbols],
            )
            self.conn.executemany(
                "INSERT INTO instrument_classifications(classification_id, symbol, valid_from, stock_type, "
                "framework_bucket, industry, industry_chain, profit_driver, trade_risk, verification_status, source) "
                "VALUES(?, ?, '2020-01-01', 'equity', 'core', 'industry', 'chain', 'driver', 'low', 'verified', 'fixture')",
                [(f"class-{symbol}", symbol) for symbol in symbols],
            )
            self.conn.execute(
                "INSERT INTO import_batches(batch_id, account_id, broker, source_path, file_sha256, imported_at, status) "
                "VALUES('sell-batch', 'a2', 'fixture', 'fixture', 'sell-hash', "
                "'2026-08-18T00:00:00+00:00', 'success')"
            )
            self.conn.executemany(
                "INSERT INTO trades(trade_id, batch_id, account_id, source_row, traded_at, trade_date, "
                "symbol, name, business_type, raw_business_type, quantity, price, settlement_amount, financing) "
                "VALUES(?, 'sell-batch', 'a2', ?, '2026-08-18T10:00:00+08:00', '2026-08-18', "
                "?, ?, 'cash_sell', 'cash_sell', '-100', '10', '1000', 0)",
                [(f"sell-{index}", index + 1, symbol, f"Stock {index}") for index, symbol in enumerate(symbols)],
            )
        request = ComparisonRequest(
            account_id="a2", date_from="2026-08-18", date_to="2026-08-18",
            opening_snapshot_date="2026-08-17", universe_snapshot_id="universe-2",
            rules=rules,
            cost_model=CostModel(
                commission_rate=D("0"), minimum_commission=D("0"), stamp_duty_rate=D("0"),
                slippage_bps=D("0"), financing_daily_rate=None,
                main_board_limit_pct=D("0.10"), growth_board_limit_pct=D("0.20"),
                beijing_limit_pct=D("0.30"), attribution_tolerance_cny=D("0.50"),
            ),
            sample_label="forward", trading_dates=("2026-08-18",),
        )

        run = run_comparison(self.conn, request)
        cards = score_week(self.conn, run.run_id, self.config_path)
        performance = cards["actual"].performance
        sell_details = [
            json.loads(row["detail_json"])
            for row in self.conn.execute(
                "SELECT detail_json FROM comparison_events WHERE run_id = ? AND track = 'actual' "
                "AND action IN ('cash_sell', 'sell') ORDER BY sequence_no",
                (run.run_id,),
            )
        ]
        filtered_sell_details = [
            json.loads(row["detail_json"])
            for row in self.conn.execute(
                "SELECT detail_json FROM comparison_events WHERE run_id = ? AND track = 'filtered' "
                "AND action IN ('cash_sell', 'sell') ORDER BY sequence_no",
                (run.run_id,),
            )
        ]

        self.assertEqual(10, len(sell_details))
        self.assertTrue(all("realized_pnl" in detail for detail in sell_details))
        self.assertEqual(10, len(filtered_sell_details))
        self.assertTrue(all("realized_pnl" in detail for detail in filtered_sell_details))
        self.assertTrue(performance["trade_stats_available"])
        self.assertTrue(cards["filtered"].performance["trade_stats_available"])
        self.assertEqual(D("0"), performance["win_rate"])
        self.assertIsNone(performance["average_holding_period"])
        self.assertFalse(performance["holding_period_available"])
        self.assertTrue(all(
            detail["holding_days"] is None
            and detail["holding_days_status"] == "opening_lot_date_unknown"
            for detail in sell_details
        ))

    def test_evidence_after_batch_cutoff_cannot_earn_points(self) -> None:
        with self.conn:
            manifest = self._load_manifest()
            for day in manifest["trading_dates"]:
                plan = manifest["plans"][day]["actual"]
                plan["orders"][0]["reason_codes"] = []
                for evidence in plan["evidence"]:
                    if evidence["snapshot_id"] == "evidence-actual-portfolio_limits":
                        evidence["available_at"] = "2026-08-10T16:00:00+08:00"
            self._replace_manifest(manifest)

        actual = score_week(self.conn, "run-1", self.config_path)["actual"]

        check = actual.components["process"]["portfolio_limits"]
        self.assertEqual(D("0"), check["score"])
        self.assertFalse(check["evidence_present"])

    def test_legacy_run_without_manifest_reports_separate_unavailable_tracks(self) -> None:
        with self.conn:
            self.conn.execute(
                "DELETE FROM comparison_events WHERE run_id = 'run-1' "
                "AND source_type = 'scoring_manifest'"
            )

        cards = score_week(self.conn, "run-1", self.config_path)

        actual = cards["actual"]
        self.assertFalse(actual.components["discipline_available"])
        self.assertIn("scoring_manifest_missing", actual.unavailable)
        self.assertFalse(actual.performance["performance_available"])
        self.assertFalse(actual.performance["attribution_available"])
        self.assertIn(
            "scoring_manifest_missing",
            actual.performance["attribution"]["unavailable"],
        )
        self.assertIsNone(cards["filtered"].total_score)

    def test_non_red_word_does_not_apply_red_violation_cap(self) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE comparison_events SET reason_codes_json = '[\"required_raw_price_missing\"]', "
                "action = 'buy' WHERE run_id = 'run-1' AND track = 'actual'"
            )
            manifest = self._load_manifest()
            for day in manifest["trading_dates"]:
                for evidence in manifest["plans"][day]["actual"]["evidence"]:
                    if evidence["snapshot_id"] in {
                        "evidence-actual-account_permission",
                        "evidence-actual-cash_and_leverage",
                    }:
                        evidence["scoring"] = {"status": "pass"}
            self._replace_manifest(manifest)

        actual = score_week(self.conn, "run-1", self.config_path)["actual"]

        self.assertNotIn("any_red_violation_total", actual.components["applied_caps"])

    def test_nonzero_daily_market_value_without_positions_marks_attribution_incomplete(self) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE comparison_daily_portfolios SET market_value = '50', cash = net_asset - 50 "
                "WHERE run_id = 'run-1' AND track = 'actual' AND trade_date = '2026-08-12'"
            )

        attribution = score_week(
            self.conn, "run-1", self.config_path
        )["actual"].performance["attribution"]

        self.assertFalse(attribution["complete"])
        self.assertIn(
            "daily_position_reconciliation_missing:actual:2026-08-12",
            attribution["unavailable"],
        )

    def test_unverified_positive_order_reason_cannot_earn_limit_points(self) -> None:
        with self.conn:
            manifest = self._load_manifest()
            for day in manifest["trading_dates"]:
                plan = manifest["plans"][day]["actual"]
                plan["orders"][0]["verification_status"] = "unverified"
                plan["evidence"] = [
                    row for row in plan["evidence"]
                    if row["snapshot_id"] != "evidence-actual-portfolio_limits"
                ]
            self._replace_manifest(manifest)

        actual = score_week(self.conn, "run-1", self.config_path)["actual"]

        check = actual.components["process"]["portfolio_limits"]
        self.assertEqual(D("0"), check["score"])
        self.assertNotIn("reason_code_violation", check["sources"])

    def test_unplanned_actual_execution_fails_plan_adherence(self) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE comparison_events SET symbol = '000002' "
                "WHERE run_id = 'run-1' AND track = 'actual'"
            )

        actual = score_week(self.conn, "run-1", self.config_path)["actual"]

        component = actual.components["execution"]["plan_adherence"]
        self.assertEqual(D("4"), component["score"])
        self.assertEqual("failed", component["subchecks"]["execution_match"]["status"])

    def test_execution_matches_only_the_plan_selected_for_its_day(self) -> None:
        manifest = self._load_manifest()
        day_two = manifest["plans"]["2026-08-12"]["actual"]
        day_two["batch_id"] = "actual-day-two-zero"
        day_two["orders"] = []
        day_two["evidence"] = []
        with self.conn:
            self.conn.execute(
                "UPDATE comparison_events SET execution_date = '2026-08-12' "
                "WHERE run_id = 'run-1' AND source_type = 'trade'"
            )
            self._replace_manifest(manifest)

        component = score_week(
            self.conn, "run-1", self.config_path
        )["actual"].components["execution"]["plan_adherence"]

        self.assertEqual("failed", component["subchecks"]["execution_match"]["status"])
        self.assertEqual("failed", component["subchecks"]["permission_match"]["status"])

    def test_actionable_plan_without_execution_fails_execution_evidence(self) -> None:
        with self.conn:
            self.conn.execute(
                "DELETE FROM comparison_events WHERE run_id = 'run-1' "
                "AND source_type = 'trade'"
            )

        component = score_week(
            self.conn, "run-1", self.config_path
        )["actual"].components["execution"]["plan_adherence"]

        self.assertEqual("failed", component["subchecks"]["execution_match"]["status"])
        self.assertEqual("passed", component["subchecks"]["permission_match"]["status"])
        self.assertLess(component["score"], D("8"))

    def test_verified_zero_order_plan_without_execution_is_compliant(self) -> None:
        manifest = self._load_manifest()
        for day in manifest["trading_dates"]:
            plan = manifest["plans"][day]["actual"]
            plan["batch_id"] = f"actual-zero-{day}"
            plan["orders"] = []
            plan["evidence"] = []
        with self.conn:
            self.conn.execute(
                "DELETE FROM comparison_events WHERE run_id = 'run-1' "
                "AND source_type = 'trade'"
            )
            self._replace_manifest(manifest)

        component = score_week(
            self.conn, "run-1", self.config_path
        )["actual"].components["execution"]["plan_adherence"]

        self.assertEqual(D("8"), component["score"])
        self.assertEqual("passed", component["subchecks"]["execution_match"]["status"])

    def test_manifest_payload_tampering_fails_closed(self) -> None:
        manifest = self._load_manifest()
        manifest["week_start"] = "PRIVATE TAMPERED VALUE"
        with self.conn:
            self._replace_manifest(manifest, rehash=False)

        actual = score_week(self.conn, "run-1", self.config_path)["actual"]

        self.assertFalse(actual.components["discipline_available"])
        self.assertEqual(D("0"), actual.total_score)
        self.assertIn("scoring_manifest_hash_mismatch", actual.unavailable)

    def test_manifest_embedded_input_hash_must_match_run(self) -> None:
        manifest = self._load_manifest()
        manifest["input_sha256"] = "different-run-input"
        with self.conn:
            self._replace_manifest(manifest)

        actual = score_week(self.conn, "run-1", self.config_path)["actual"]

        self.assertFalse(actual.components["discipline_available"])
        self.assertEqual(D("0"), actual.total_score)
        self.assertIn("scoring_manifest_input_mismatch", actual.unavailable)

    def test_single_exit_reason_only_fails_its_exact_subcheck(self) -> None:
        base_manifest = self._load_manifest()
        for reason in ("missing_stress_stop", "missing_stress_stop_price"):
            with self.subTest(reason=reason):
                manifest = json.loads(json.dumps(base_manifest))
                for day in manifest["trading_dates"]:
                    manifest["plans"][day]["actual"]["orders"][0]["reason_codes"] = [
                        reason
                    ]
                with self.conn:
                    self.conn.execute("DELETE FROM weekly_scorecards")
                    self._replace_manifest(manifest)

                component = score_week(
                    self.conn, "run-1", self.config_path
                )["actual"].components["process"]["exit_and_risk_plan"]

                self.assertEqual(5, component["passed_checks"])
                self.assertEqual(6, component["available_checks"])
                self.assertEqual(D("10") * D("5") / D("6"), component["score"])
                self.assertEqual("failed", component["subchecks"]["stress_stop"]["status"])
                self.assertEqual("passed", component["subchecks"]["logic_invalidation"]["status"])

    def test_missing_weight_reasons_fail_only_the_named_weight_subcheck(self) -> None:
        base_manifest = self._load_manifest()
        for reason, failed_name in (
            ("missing_target_weight", "target_weight"),
            ("missing_max_weight", "max_weight"),
        ):
            with self.subTest(reason=reason):
                manifest = json.loads(json.dumps(base_manifest))
                for day in manifest["trading_dates"]:
                    manifest["plans"][day]["actual"]["orders"][0]["reason_codes"] = [
                        reason
                    ]
                with self.conn:
                    self.conn.execute("DELETE FROM weekly_scorecards")
                    self._replace_manifest(manifest)

                component = score_week(
                    self.conn, "run-1", self.config_path
                )["actual"].components["process"]["exit_and_risk_plan"]

                self.assertEqual(5, component["passed_checks"])
                self.assertEqual(6, component["available_checks"])
                self.assertEqual(D("10") * D("5") / D("6"), component["score"])
                for name in (
                    "target_weight", "max_weight", "risk_budget", "stress_stop",
                    "max_open_gap", "logic_invalidation",
                ):
                    expected = "failed" if name == failed_name else "passed"
                    self.assertEqual(expected, component["subchecks"][name]["status"])

    def test_within_position_limit_proves_only_single_stock(self) -> None:
        manifest = self._load_manifest()
        for day in manifest["trading_dates"]:
            plan = manifest["plans"][day]["actual"]
            plan["orders"][0]["reason_codes"] = ["within_position_limit"]
            plan["evidence"] = [
                row for row in plan["evidence"]
                if row["signal_type"] != "portfolio_limits"
            ]
        with self.conn:
            self._replace_manifest(manifest)

        component = score_week(
            self.conn, "run-1", self.config_path
        )["actual"].components["process"]["portfolio_limits"]

        self.assertEqual(D("2.5"), component["score"])
        self.assertEqual("passed", component["subchecks"]["single_stock"]["status"])
        for name in ("industry", "industry_chain", "profit_driver"):
            self.assertEqual("failed", component["subchecks"][name]["status"])

    def test_profit_driver_absolute_limit_is_an_exact_red_subcheck(self) -> None:
        manifest = self._load_manifest()
        for day in manifest["trading_dates"]:
            plan = manifest["plans"][day]["actual"]
            plan["orders"][0]["reason_codes"] = ["profit_driver_absolute_limit"]
            for evidence in plan["evidence"]:
                if evidence["signal_type"] == "portfolio_limits":
                    evidence["signal_type"] = "concentration_gate"
                    evidence["scoring"] = {"status": "pass"}
        with self.conn:
            self.conn.execute(
                "UPDATE comparison_events SET reason_codes_json = '[]', action = 'buy' "
                "WHERE run_id = 'run-1' AND source_type = 'trade'"
            )
            self._replace_manifest(manifest)

        actual = score_week(self.conn, "run-1", self.config_path)["actual"]

        for section, component_name in (
            ("process", "portfolio_limits"),
            ("risk", "concentration"),
        ):
            component = actual.components[section][component_name]
            self.assertEqual(D("7.5"), component["score"])
            self.assertEqual(
                "failed", component["subchecks"]["profit_driver"]["status"]
            )
            for name in ("single_stock", "industry", "industry_chain"):
                self.assertEqual("passed", component["subchecks"][name]["status"])
        self.assertIn("any_red_violation_total", actual.components["applied_caps"])
        self.assertLessEqual(actual.total_score, D("60"))

    def test_missing_recorded_cost_fields_cannot_earn_feasibility_points(self) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE comparison_events SET commission = NULL, stamp_duty = NULL, fees = NULL, "
                "slippage = NULL WHERE run_id = 'run-1' AND track = 'actual'"
            )

        actual = score_week(self.conn, "run-1", self.config_path)["actual"]

        component = actual.components["execution"]["feasibility_and_costs"]
        self.assertEqual(D("3"), component["score"])
        self.assertEqual("failed", component["subchecks"]["recorded_costs"]["status"])
        self.assertFalse(actual.performance["costs_available"])
        self.assertIsNone(actual.performance["commission"])


if __name__ == "__main__":
    unittest.main()
