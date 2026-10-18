from __future__ import annotations

import csv
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from investment_ledger.comparison_reports import (
    COMPARISON_OUTPUT_FILES,
    write_comparison_reports,
)
from investment_ledger.db import connect, initialize


PRIVATE_ACCOUNT = "GF-PRIVATE-ACCOUNT-998877"
PRIVATE_THESIS = "PRIVATE THESIS: customer and catalyst notes"


class ComparisonReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.conn = connect(self.root / "ledger.sqlite3")
        initialize(self.conn)
        self._seed_run()

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def _seed_run(self) -> None:
        opening = {
            "snapshot": {"net_asset": "100", "cash": "100", "debt": "0"},
            "positions": [],
            "private_note": PRIVATE_ACCOUNT,
        }
        performance = {
            "available": True,
            "unavailable": [],
            "sample_label": "forward",
            "calendar": ["2026-08-11", "2026-08-12"],
            "time_weighted_return": "0.02",
            "cumulative_return": "0.02",
            "ending_net_asset": "102",
            "external_flows": "0",
            "maximum_drawdown": "-0.01",
            "downside_volatility": None,
            "turnover": "0.10",
            "costs_available": True,
            "commission": "1",
            "stamp_duty": "0",
            "fees": "1",
            "slippage": "0.5",
            "financing_interest": "0",
            "closed_trades": 0,
            "trade_stats_available": False,
            "win_rate": None,
            "profit_factor": None,
            "average_holding_period": None,
            "excess_return_vs_hold": "0.01",
            "excess_return_vs_filtered": "0.005",
            "attribution": {
                "available": True,
                "complete": True,
                "components": {
                    "opening_holding_return": "0",
                    "source_sale_timing": "0.5",
                    "target_buy_timing": "0.2",
                    "position_size": "0.4",
                    "security_selection": "0.3",
                    "financing_and_cash_drag": "0",
                    "explicit_costs": "-0.4",
                },
                "residual": "0",
                "active_excess_pnl": "1",
                "tolerance_cny": "1.00",
                "unavailable": [],
            },
        }
        with self.conn:
            self.conn.execute(
                "INSERT INTO accounts(account_id, broker, created_at) VALUES(?, 'gf', ?)",
                (PRIVATE_ACCOUNT, "2026-08-01T00:00:00+00:00"),
            )
            self.conn.execute(
                "INSERT INTO instruments(symbol, exchange, name) VALUES('000001', 'SZ', 'Alpha')"
            )
            self.conn.execute(
                "INSERT INTO rule_versions(rule_id, rules_json, rules_sha256, created_at) "
                "VALUES('rules-v1-test', '{}', 'rule-sha', '2026-08-01T00:00:00+00:00')"
            )
            self.conn.execute(
                "INSERT INTO universe_snapshots(snapshot_id, week_start, cutoff_ts, account_id, "
                "holdings_as_of, source_hashes_json, content_sha256, schema_version, "
                "verification_status, created_at) VALUES(" 
                "'universe-1', '2026-08-10', '2026-08-10T15:00:00+08:00', ?, "
                "'2026-08-10', ?, 'universe-sha', '1', 'verified', "
                "'2026-08-10T15:00:00+08:00')",
                (PRIVATE_ACCOUNT, json.dumps({"watchlist_sha256": "watch-sha"})),
            )
            self.conn.execute(
                "INSERT INTO universe_members(snapshot_id, symbol, name, stage, source, eligible, "
                "classification_status) VALUES(" 
                "'universe-1', '000001', 'Alpha', 'holding', 'holdings', 1, 'verified')"
            )
            self.conn.execute(
                "INSERT INTO comparison_runs(run_id, account_id, date_from, date_to, "
                "opening_snapshot_date, opening_state_json, opening_state_sha256, "
                "universe_snapshot_id, rule_id, cost_model_json, input_sha256, sample_label, "
                "status, started_at, completed_at, error) VALUES(" 
                "'run-1', ?, '2026-08-11', '2026-08-12', '2026-08-10', ?, "
                "'opening-sha', 'universe-1', 'rules-v1-test', ?, 'input-sha', 'forward', "
                "'incomplete', '2026-08-12T08:00:00+00:00', "
                "'2026-08-12T08:01:00+00:00', NULL)",
                (
                    PRIVATE_ACCOUNT,
                    json.dumps(opening),
                    json.dumps(
                        {
                            "commission_rate": "0.0003",
                            "attribution_tolerance_cny": "1.00",
                        },
                        sort_keys=True,
                    ),
                ),
            )
            for track, ending, complete, missing in (
                ("actual", "102", 1, []),
                ("filtered", "101.5", 1, []),
                ("shadow", "99", 0, ["missing_shadow_evidence"]),
                ("hold", "101", 1, []),
            ):
                for day, nav in (("2026-08-11", "100"), ("2026-08-12", ending)):
                    self.conn.execute(
                        "INSERT INTO comparison_daily_portfolios(run_id, track, trade_date, cash, debt, "
                        "market_value, net_asset, external_flow, drawdown, complete, missing_data_json) "
                        "VALUES('run-1', ?, ?, ?, '0', '0', ?, '0', ?, ?, ?)",
                        (
                            track,
                            day,
                            nav,
                            nav,
                            "0" if day == "2026-08-11" else "-0.01",
                            complete,
                            json.dumps(missing),
                        ),
                    )
            self.conn.execute(
                "INSERT INTO comparison_events(run_id, track, sequence_no, source_type, source_id, "
                "intent_source, decision_date, execution_date, symbol, action, requested_quantity, "
                "filled_quantity, fill_price, gross_amount, commission, stamp_duty, fees, slippage, "
                "execution_status, reason_codes_json, detail_json) VALUES(" 
                "'run-1', 'actual', 1, 'trade', 'trade-1', 'broker_execution', '2026-08-10', "
                "'2026-08-11', '000001', 'buy', '10', '10', '10', '100', '1', '0', '1', "
                "'0.5', 'filled', '[]', ?)",
                (json.dumps({"account_id": PRIVATE_ACCOUNT, "note": PRIVATE_ACCOUNT}),),
            )
            for track, total, completeness, comparable in (
                ("actual", "80", "0.90", 0),
                ("filtered", None, "0", 0),
                ("shadow", "60", "0.50", 0),
                ("hold", None, "0", 0),
            ):
                components = {
                    "applied_caps": ["incomplete_daily_plan_total"] if track == "shadow" else [],
                    "capped_totals": {"process": "40", "risk": "25", "execution": "15", "total": total},
                    "private": PRIVATE_ACCOUNT,
                }
                self.conn.execute(
                    "INSERT INTO weekly_scorecards(scorecard_id, run_id, track, week_start, "
                    "process_score, risk_score, execution_score, total_score, evidence_completeness, "
                    "comparable, component_json, unavailable_json, performance_json, scoring_sha256, "
                    "report_version, created_at) VALUES(?, 'run-1', ?, '2026-08-10', ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                    "'scoring-sha', 'scoring-v1-test', '2026-08-12T09:00:00+00:00')",
                    (
                        f"score-{track}",
                        track,
                        None if total is None else "40",
                        None if total is None else "25",
                        None if total is None else "15",
                        total,
                        completeness,
                        comparable,
                        json.dumps(components),
                        json.dumps(["missing_component"] if track == "shadow" else []),
                        json.dumps(performance),
                    ),
                )
            self.conn.execute(
                "INSERT INTO market_prices(symbol, trade_date, open, high, low, close, source) "
                "VALUES('000001', '2026-08-12', '999', '999', '999', '999', 'CURRENT-MUTABLE-MARKER')"
            )

    def _insert_scoring_manifest(self, manifest: dict[str, object]) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO comparison_events(run_id, track, sequence_no, source_type, "
                "source_id, intent_source, action, execution_status, reason_codes_json, "
                "detail_json) VALUES('run-1', 'actual', 2, 'scoring_manifest', ?, "
                "'comparison_manifest', 'scoring_manifest', 'filled', '[]', ?)",
                ("f" * 64, json.dumps(manifest)),
            )

    def _exported_manifest(self, out: Path) -> dict[str, object]:
        with (out / "comparison-events.csv").open(
            encoding="utf-8-sig", newline=""
        ) as handle:
            rows = list(csv.DictReader(handle))
        manifest_rows = [
            row for row in rows if row["source_type"] == "scoring_manifest"
        ]
        self.assertEqual(1, len(manifest_rows))
        return json.loads(manifest_rows[0]["detail"])

    def test_writes_exactly_seven_private_run_persisted_artifacts(self) -> None:
        out = self.root / "report"

        paths = write_comparison_reports(self.conn, "run-1", out)

        self.assertEqual(COMPARISON_OUTPUT_FILES, tuple(path.name for path in paths))
        self.assertEqual(set(COMPARISON_OUTPUT_FILES), {path.name for path in out.iterdir()})
        report = (out / "report.md").read_text(encoding="utf-8")
        for heading in (
            "数据完整性与截止时间",
            "四轨收益与风险",
            "纪律评分（收益不参与评分）",
            "实盘 / 框架过滤 / AI影子逐笔对照",
            "主动交易相对持有不动归因",
            "规则观察与候选",
            "下周唯一最高优先级动作",
        ):
            self.assertIn(heading, report)
        self.assertIn("not comparable", report)
        self.assertIn("scorecard_unavailable:shadow:missing_component", report)

        summary = json.loads((out / "comparison-summary.json").read_text(encoding="utf-8"))
        self.assertEqual("input-sha", summary["source_hashes"]["comparison_input_sha256"])
        self.assertEqual("rule-sha", summary["versions"]["rules_sha256"])
        self.assertEqual("scoring-v1-test", summary["versions"]["scoring_report_version"])
        self.assertEqual("incomplete", summary["track_status"]["shadow"])
        self.assertEqual(["missing_shadow_evidence"], summary["missing_data"]["shadow"])
        self.assertEqual(
            ["incomplete_daily_plan_total"],
            summary["scorecards"]["shadow"]["applied_caps"],
        )

        combined = "\n".join(
            path.read_text(encoding="utf-8-sig") for path in paths
        )
        self.assertNotIn(PRIVATE_ACCOUNT, combined)
        self.assertNotIn("CURRENT-MUTABLE-MARKER", combined)
        self.assertNotIn("999", (out / "track-summary.csv").read_text(encoding="utf-8-sig"))

    def test_exact_scoring_hash_is_required_when_run_has_multiple_scorecard_sets(self) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO weekly_scorecards(scorecard_id, run_id, track, week_start, "
                "process_score, risk_score, execution_score, total_score, evidence_completeness, "
                "comparable, component_json, unavailable_json, performance_json, scoring_sha256, "
                "report_version, created_at) SELECT 'alternate-' || scorecard_id, run_id, track, "
                "week_start, process_score, risk_score, execution_score, total_score, "
                "evidence_completeness, comparable, component_json, unavailable_json, "
                "performance_json, 'alternate-scoring-sha', 'alternate-v2', "
                "'2026-08-11T09:00:00+00:00' FROM weekly_scorecards WHERE run_id = 'run-1'"
            )

        ambiguous = self.root / "ambiguous"
        with self.assertRaisesRegex(ValueError, "ambiguous scoring config"):
            write_comparison_reports(self.conn, "run-1", ambiguous)
        self.assertFalse(ambiguous.exists())

        selected = self.root / "selected"
        write_comparison_reports(
            self.conn, "run-1", selected, scoring_sha256="scoring-sha"
        )
        summary = json.loads(
            (selected / "comparison-summary.json").read_text(encoding="utf-8")
        )
        self.assertEqual("scoring-sha", summary["source_hashes"]["scoring_sha256"])
        self.assertEqual(
            "scoring-v1-test", summary["versions"]["scoring_report_version"]
        )

        with self.assertRaisesRegex(ValueError, "scorecards not found"):
            write_comparison_reports(
                self.conn,
                "run-1",
                self.root / "unknown-scoring",
                scoring_sha256="not-present",
            )

    def test_scoring_manifest_exports_only_allowlisted_audit_projection(self) -> None:
        manifest = {
            "manifest_version": 1,
            "input_sha256": "manifest-input-sha",
            "week_start": "2026-08-10",
            "trading_dates": ["2026-08-11", "2026-08-12"],
            "attribution_tolerance_cny": "1.00",
            "benchmark_symbols": ["000001"],
            "price_adjustments": {"000001": "none"},
            "price_bars": {"private_note": PRIVATE_THESIS},
            "plans": {
                "2026-08-11": {
                    "actual": {
                        "batch_id": "batch-1",
                        "as_of_date": "2026-08-10",
                        "cutoff_ts": "2026-08-10T15:00:00+08:00",
                        "execution_cutoff_ts": "2026-08-11T09:15:00+08:00",
                        "next_session_date": "2026-08-11",
                        "intent_source": "model",
                        "verification_status": "verified",
                        "status": "ready",
                        "orders": [{
                            "decision_id": "decision-1",
                            "batch_id": "batch-1",
                            "track": "actual",
                            "sequence_no": 1,
                            "symbol": "000001",
                            "action": "buy",
                            "permission": "allowed",
                            "logic_invalidation": PRIVATE_THESIS,
                            "reason_codes": [PRIVATE_THESIS],
                            "evidence_snapshot_ids": ["evidence-1"],
                            "verification_status": "verified",
                        }],
                        "evidence": [{
                            "snapshot_id": "evidence-1",
                            "verification_status": "verified",
                            "payload_sha256": "payload-sha",
                            "source_sha256": "source-sha",
                            "private_note": PRIVATE_THESIS,
                        }],
                        "private_note": PRIVATE_THESIS,
                    },
                    "filtered": None,
                    "shadow": None,
                }
            },
            "private_note": PRIVATE_THESIS,
        }
        with self.conn:
            self.conn.execute(
                "INSERT INTO comparison_events(run_id, track, sequence_no, source_type, "
                "source_id, intent_source, action, execution_status, reason_codes_json, "
                "detail_json) VALUES('run-1', 'actual', 2, 'scoring_manifest', ?, ?, ?, "
                "'unavailable', ?, ?)",
                (
                    PRIVATE_THESIS,
                    PRIVATE_THESIS,
                    PRIVATE_THESIS,
                    json.dumps([PRIVATE_THESIS]),
                    json.dumps(manifest),
                ),
            )

        out = self.root / "private-manifest"
        paths = write_comparison_reports(self.conn, "run-1", out)

        self.assertEqual(7, len(paths))
        for path in paths:
            self.assertNotIn(
                PRIVATE_THESIS, path.read_text(encoding="utf-8-sig"), path.name
            )
        events = (out / "comparison-events.csv").read_text(encoding="utf-8-sig")
        self.assertIn("manifest-input-sha", events)
        self.assertIn("logic_invalidation_sha256", events)
        self.assertNotIn("logic_invalidation\"", events)

    def test_scoring_manifest_hashes_safe_looking_opaque_identifiers(self) -> None:
        batch_id = "safe-batch-token"
        decision_id = "safe-decision-token"
        evidence_id = "safe-evidence-token"
        self._insert_scoring_manifest({
            "manifest_version": 2,
            "plans": {
                "2026-08-11": {
                    "actual": {
                        "batch_id": batch_id,
                        "orders": [{
                            "decision_id": decision_id,
                            "batch_id": batch_id,
                            "symbol": "000001",
                            "action": "buy",
                            "evidence_snapshot_ids": [evidence_id],
                        }],
                        "evidence": [{
                            "snapshot_id": evidence_id,
                            "payload_sha256": "a" * 64,
                            "source_sha256": "b" * 64,
                        }],
                    },
                    "filtered": None,
                    "shadow": None,
                }
            },
        })

        out = self.root / "hashed-manifest-identifiers"
        write_comparison_reports(self.conn, "run-1", out)
        projection = self._exported_manifest(out)
        batch = projection["plans"]["2026-08-11"]["actual"]
        order = batch["orders"][0]
        evidence = batch["evidence"][0]

        for value in (
            batch["batch_id"],
            order["batch_id"],
            order["decision_id"],
            order["evidence_snapshot_ids"][0],
            evidence["snapshot_id"],
        ):
            self.assertRegex(value, r"^sha256:[0-9a-f]{64}$")
        self.assertEqual(batch["batch_id"], order["batch_id"])
        self.assertEqual(
            order["evidence_snapshot_ids"][0], evidence["snapshot_id"]
        )
        exported = json.dumps(projection, sort_keys=True)
        for raw_identifier in (batch_id, decision_id, evidence_id):
            self.assertNotIn(raw_identifier, exported)

    def test_scoring_manifest_v2_retains_controlled_audit_semantics(self) -> None:
        actions = ("hold", "buy", "add", "trim", "exit", "repay_debt")
        trade_types = (
            "long_term", "swing", "position", "execution", "risk_exit", "execution",
        )
        orders = []
        for sequence, (action, trade_type) in enumerate(
            zip(actions, trade_types, strict=True), start=1
        ):
            orders.append({
                "decision_id": f"decision-{sequence}",
                "batch_id": "batch-v2",
                "track": "actual",
                "sequence_no": sequence,
                "symbol": "000001",
                "action": action,
                "trade_type": trade_type,
                "permission": "allowed",
                "logic_invalidation_present": action == "exit",
                "valid_from": "2026-08-11",
                "valid_until": "2026-08-12",
                "verification_status": "verified",
                "reason_codes": [
                    "profit_driver_absolute_limit",
                    "within_position_limit",
                    PRIVATE_THESIS,
                ],
                "evidence_snapshot_ids": [],
            })
        self._insert_scoring_manifest({
            "manifest_version": 2,
            "plans": {
                "2026-08-11": {
                    "actual": {
                        "batch_id": "batch-v2",
                        "intent_source": "pretrade-plan",
                        "orders": orders,
                        "evidence": [],
                    },
                    "filtered": None,
                    "shadow": None,
                }
            },
        })

        out = self.root / "manifest-v2-semantics"
        write_comparison_reports(self.conn, "run-1", out)
        projection = self._exported_manifest(out)
        batch = projection["plans"]["2026-08-11"]["actual"]
        exported_orders = batch["orders"]

        self.assertEqual("pretrade-plan", batch.get("intent_source"))
        self.assertEqual(list(actions), [row.get("action") for row in exported_orders])
        self.assertEqual(
            list(trade_types), [row.get("trade_type") for row in exported_orders]
        )
        self.assertEqual(
            [False, False, False, False, True, False],
            [row.get("logic_invalidation_present") for row in exported_orders],
        )
        for row in exported_orders:
            reasons = row.get("reason_codes")
            self.assertIsInstance(reasons, list)
            self.assertEqual(
                ["profit_driver_absolute_limit", "within_position_limit"],
                reasons[:2],
            )
            self.assertRegex(reasons[2], r"^sha256:[0-9a-f]{64}$")
        self.assertNotIn(
            PRIVATE_THESIS, json.dumps(projection, ensure_ascii=False, sort_keys=True)
        )

    def test_generation_pointer_swap_keeps_complete_old_or_new_report(self) -> None:
        out = self.root / "report"
        write_comparison_reports(self.conn, "run-1", out)
        old_summary = (out / "comparison-summary.json").read_bytes()
        with self.conn:
            self.conn.execute(
                "UPDATE comparison_runs SET input_sha256 = 'new-input-sha' "
                "WHERE run_id = 'run-1'"
            )
        real_replace = os.replace
        observed = False

        def inspect_before_pointer_swap(source: object, destination: object) -> None:
            nonlocal observed
            if Path(destination) == out and Path(source).is_symlink():
                observed = True
                self.assertEqual(
                    set(COMPARISON_OUTPUT_FILES), {path.name for path in out.iterdir()}
                )
                self.assertEqual(
                    old_summary, (out / "comparison-summary.json").read_bytes()
                )
            real_replace(source, destination)

        with patch(
            "investment_ledger.comparison_reports.os.replace",
            side_effect=inspect_before_pointer_swap,
        ):
            write_comparison_reports(self.conn, "run-1", out)

        self.assertTrue(observed)
        self.assertTrue(out.is_symlink())
        self.assertEqual(set(COMPARISON_OUTPUT_FILES), {path.name for path in out.iterdir()})
        self.assertIn(
            "new-input-sha",
            (out / "comparison-summary.json").read_text(encoding="utf-8"),
        )

    def test_report_pointer_failure_preserves_previous_generation_and_cleans_stage(self) -> None:
        out = self.root / "report-pointer-failure"
        write_comparison_reports(self.conn, "run-1", out)
        old_files = {name: (out / name).read_bytes() for name in COMPARISON_OUTPUT_FILES}
        generation_root = self.root / ".report-pointer-failure.comparison-generations"
        old_generations = {path.name for path in generation_root.iterdir()}
        real_replace = os.replace
        failed = False

        def fail_pointer_swap(source: object, destination: object) -> None:
            nonlocal failed
            if Path(destination) == out and Path(source).is_symlink() and not failed:
                failed = True
                raise OSError("simulated report pointer failure")
            real_replace(source, destination)

        with patch(
            "investment_ledger.comparison_reports.os.replace",
            side_effect=fail_pointer_swap,
        ):
            with self.assertRaisesRegex(OSError, "simulated report pointer failure"):
                write_comparison_reports(self.conn, "run-1", out)

        self.assertTrue(out.is_symlink())
        self.assertEqual(
            old_files,
            {name: (out / name).read_bytes() for name in COMPARISON_OUTPUT_FILES},
        )
        self.assertEqual(
            old_generations, {path.name for path in generation_root.iterdir()}
        )
        self.assertFalse(any(
            path.name.startswith(".report-pointer-failure.comparison-pointer-")
            or path.name.startswith(".report-pointer-failure.comparison-rollback-")
            for path in self.root.iterdir()
        ))

    def test_publish_failure_restores_old_generation_and_journal(self) -> None:
        out = self.root / "report"
        journal = self.root / "weekly.md"
        write_comparison_reports(self.conn, "run-1", out, journal_path=journal)
        old_files = {name: (out / name).read_bytes() for name in COMPARISON_OUTPUT_FILES}
        old_journal = journal.read_bytes()
        with self.conn:
            self.conn.execute(
                "UPDATE comparison_runs SET input_sha256 = 'new-input-sha' "
                "WHERE run_id = 'run-1'"
            )
        real_replace = os.replace

        def fail_on_journal(source: object, destination: object) -> None:
            if Path(destination) == journal:
                raise OSError("simulated journal publish failure")
            real_replace(source, destination)

        with patch(
            "investment_ledger.comparison_reports.os.replace",
            side_effect=fail_on_journal,
        ):
            with self.assertRaisesRegex(OSError, "simulated journal publish failure"):
                write_comparison_reports(
                    self.conn, "run-1", out, journal_path=journal
                )

        self.assertEqual(set(COMPARISON_OUTPUT_FILES), {path.name for path in out.iterdir()})
        self.assertEqual(old_files, {name: (out / name).read_bytes() for name in COMPARISON_OUTPUT_FILES})
        self.assertEqual(old_journal, journal.read_bytes())

    def test_unexpected_destination_file_fails_closed_without_deleting_content(self) -> None:
        out = self.root / "report-unexpected"
        out.mkdir()
        for name in COMPARISON_OUTPUT_FILES:
            (out / name).write_text(f"old:{name}", encoding="utf-8")
        user_file = out / "user-notes.txt"
        user_file.write_text(PRIVATE_THESIS, encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "unexpected report destination files"):
            write_comparison_reports(self.conn, "run-1", out)

        self.assertEqual(PRIVATE_THESIS, user_file.read_text(encoding="utf-8"))
        for name in COMPARISON_OUTPUT_FILES:
            self.assertEqual(f"old:{name}", (out / name).read_text(encoding="utf-8"))

    def test_existing_normal_report_directory_requires_explicit_migration_before_rename(self) -> None:
        out = self.root / "legacy-report-directory"
        out.mkdir()
        original = {}
        for name in COMPARISON_OUTPUT_FILES:
            content = f"legacy:{name}"
            original[name] = content
            (out / name).write_text(content, encoding="utf-8")

        with patch(
            "investment_ledger.comparison_reports.os.replace", wraps=os.replace
        ) as replace:
            with self.assertRaisesRegex(ValueError, "migration"):
                write_comparison_reports(self.conn, "run-1", out)
        replace.assert_not_called()

        self.assertFalse(out.is_symlink())
        self.assertEqual(
            original,
            {
                name: (out / name).read_text(encoding="utf-8")
                for name in COMPARISON_OUTPUT_FILES
            },
        )

    def test_managed_name_symlink_in_existing_report_directory_is_rejected(self) -> None:
        out = self.root / "report-with-managed-symlink"
        out.mkdir()
        external = self.root / "external-report.md"
        external.write_text(PRIVATE_THESIS, encoding="utf-8")
        for name in COMPARISON_OUTPUT_FILES:
            target = out / name
            if name == "report.md":
                target.symlink_to(external)
            else:
                target.write_text(f"old:{name}", encoding="utf-8")

        with patch(
            "investment_ledger.comparison_reports.os.replace", wraps=os.replace
        ) as replace:
            with self.assertRaisesRegex(ValueError, "symlink"):
                write_comparison_reports(self.conn, "run-1", out)
        replace.assert_not_called()

        self.assertTrue((out / "report.md").is_symlink())
        self.assertEqual(PRIVATE_THESIS, external.read_text(encoding="utf-8"))

    def test_incomplete_opening_nav_still_reports_unverified_snapshot_quantity_changes(self) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE comparison_runs SET opening_state_json = ? WHERE run_id = 'run-1'",
                (json.dumps({
                    "snapshot": {"net_asset": None, "cash": None, "debt": None},
                    "positions": [],
                }),),
            )
            self.conn.execute(
                "UPDATE comparison_daily_portfolios SET complete = 0, "
                "missing_data_json = '[\"opening_nav_unavailable\"]' "
                "WHERE run_id = 'run-1' AND track = 'actual'"
            )
            for day in ("2026-08-10", "2026-08-12"):
                self.conn.execute(
                    "INSERT INTO account_snapshots(account_id, as_of_date, net_asset, cash, debt, "
                    "stock_market_value, verification_status, verification_reasons_json, "
                    "reconciliation_tolerance) VALUES(?, ?, NULL, NULL, NULL, NULL, "
                    "'unverified', '[\"missing_account_summary\"]', '1.00')",
                    (PRIVATE_ACCOUNT, day),
                )
            self.conn.execute(
                "INSERT INTO account_snapshot_positions(account_id, as_of_date, symbol, name, "
                "quantity, verification_status) VALUES(?, '2026-08-10', '000001', 'Alpha', "
                "'100', 'verified')",
                (PRIVATE_ACCOUNT,),
            )
            self.conn.execute(
                "INSERT INTO account_snapshot_positions(account_id, as_of_date, symbol, name, "
                "quantity, verification_status) VALUES(?, '2026-08-12', '000001', 'Alpha', "
                "'70', 'verified')",
                (PRIVATE_ACCOUNT,),
            )

        out = self.root / "holdings-change-report"
        write_comparison_reports(self.conn, "run-1", out)

        summary = json.loads((out / "comparison-summary.json").read_text(encoding="utf-8"))
        self.assertEqual(
            [{
                "symbol": "000001",
                "opening_quantity": "100",
                "closing_quantity": "70",
                "quantity_change": "-30",
                "verified": False,
                "explanation_status": "unexplained_unverified",
            }],
            summary["holdings_quantity_changes"],
        )
        self.assertFalse(summary["holdings_quantity_changes_verified"])
        report = (out / "report.md").read_text(encoding="utf-8")
        self.assertIn("期初至期末持仓数量变化", report)
        self.assertIn(
            "| 000001 | 100 | 70 | -30 | false | unexplained_unverified |",
            report,
        )
        self.assertNotIn("精确持仓", report)
        self.assertNotIn(PRIVATE_ACCOUNT, report)

    def test_negative_share_change_is_explained_with_verified_snapshots(self) -> None:
        with self.conn:
            self.conn.execute(
                "DELETE FROM comparison_events WHERE run_id = 'run-1'"
            )
            for day in ("2026-08-10", "2026-08-12"):
                self.conn.execute(
                    "INSERT INTO account_snapshots(account_id, as_of_date, net_asset, cash, debt, "
                    "stock_market_value, verification_status, verification_reasons_json, "
                    "reconciliation_tolerance) VALUES(?, ?, '100', '0', '0', '100', "
                    "'verified', '[]', '1.00')",
                    (PRIVATE_ACCOUNT, day),
                )
            for day, quantity in (("2026-08-10", "100"), ("2026-08-12", "70")):
                self.conn.execute(
                    "INSERT INTO account_snapshot_positions(account_id, as_of_date, symbol, name, "
                    "quantity, verification_status) VALUES(?, ?, '000001', 'Alpha', ?, 'verified')",
                    (PRIVATE_ACCOUNT, day, quantity),
                )
            self.conn.execute(
                "INSERT INTO comparison_events(run_id, track, sequence_no, source_type, source_id, "
                "intent_source, execution_date, symbol, action, filled_quantity, execution_status, "
                "reason_codes_json, detail_json) VALUES('run-1', 'actual', 1, 'corporate_action', "
                "'action-1', 'broker_execution', '2026-08-12', '000001', 'share_change', '-30', "
                "'filled', '[]', '{}')"
            )

        out = self.root / "negative-share-change"
        write_comparison_reports(self.conn, "run-1", out)

        summary = json.loads((out / "comparison-summary.json").read_text(encoding="utf-8"))
        self.assertEqual("-30", summary["holdings_quantity_changes"][0]["quantity_change"])
        self.assertTrue(summary["holdings_quantity_changes"][0]["verified"])
        self.assertEqual(
            "explained",
            summary["holdings_quantity_changes"][0]["explanation_status"],
        )

    def test_not_comparable_uses_exact_scorecard_availability_reason(self) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE comparison_daily_portfolios SET complete = 1, missing_data_json = '[]' "
                "WHERE run_id = 'run-1'"
            )
            self.conn.execute(
                "UPDATE weekly_scorecards SET comparable = 1 "
                "WHERE run_id = 'run-1' AND track = 'actual'"
            )
            self.conn.execute(
                "DELETE FROM weekly_scorecards WHERE run_id = 'run-1' AND track = 'shadow'"
            )

        out = self.root / "missing-shadow-scorecard"
        write_comparison_reports(self.conn, "run-1", out)

        summary = json.loads((out / "comparison-summary.json").read_text(encoding="utf-8"))
        self.assertEqual(
            ["scorecard_missing:shadow"],
            summary["discipline_comparison_reason_codes"],
        )
        report = (out / "report.md").read_text(encoding="utf-8")
        comparison = report.split("## 纪律评分（收益不参与评分）", 1)[1]
        priority = report.split("## 下周唯一最高优先级动作", 1)[1]
        self.assertIn("scorecard_missing:shadow", comparison)
        self.assertIn("scorecard_missing:shadow", priority)
        self.assertNotIn("未达到评分配置证据阈值", comparison)

    def test_not_comparable_collects_all_actual_and_shadow_reasons(self) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE comparison_daily_portfolios SET complete = 1, missing_data_json = '[]' "
                "WHERE run_id = 'run-1'"
            )
            for track, reasons in (
                ("actual", ["actual_missing", "shared", "actual_missing"]),
                ("shadow", ["shadow_missing", "shared", "shadow_missing"]),
            ):
                self.conn.execute(
                    "UPDATE weekly_scorecards SET total_score = NULL, comparable = 0, "
                    "unavailable_json = ? WHERE run_id = 'run-1' AND track = ?",
                    (json.dumps(reasons), track),
                )

        out = self.root / "all-comparability-reasons"
        write_comparison_reports(self.conn, "run-1", out)

        expected = sorted({
            "scorecard_unavailable:actual:actual_missing",
            "scorecard_unavailable:actual:shared",
            "scorecard_unavailable:shadow:shadow_missing",
            "scorecard_unavailable:shadow:shared",
        })
        summary = json.loads(
            (out / "comparison-summary.json").read_text(encoding="utf-8")
        )
        self.assertEqual(expected, summary["discipline_comparison_reason_codes"])
        report = (out / "report.md").read_text(encoding="utf-8")
        comparison = report.split("## 纪律评分（收益不参与评分）", 1)[1]
        priority = report.split("## 下周唯一最高优先级动作", 1)[1]
        for reason in expected:
            self.assertIn(reason, comparison)
            self.assertIn(reason, priority)

    def test_zero_daily_rows_propagate_exact_opening_failure_reason(self) -> None:
        with self.conn:
            self.conn.execute(
                "DELETE FROM weekly_scorecards WHERE run_id = 'run-1'"
            )
            self.conn.execute(
                "DELETE FROM comparison_events WHERE run_id = 'run-1'"
            )
            self.conn.execute(
                "DELETE FROM comparison_daily_portfolios WHERE run_id = 'run-1'"
            )
            self.conn.execute(
                "UPDATE comparison_runs SET opening_state_json = ?, error = ?, "
                "status = 'incomplete' WHERE run_id = 'run-1'",
                (
                    json.dumps({
                        "snapshot": {"net_asset": None, "cash": None, "debt": None},
                        "positions": [],
                    }),
                    "holdings_only_opening;opening_account_totals_missing",
                ),
            )

        out = self.root / "no-opening-nav-report"
        write_comparison_reports(self.conn, "run-1", out)

        summary = json.loads((out / "comparison-summary.json").read_text(encoding="utf-8"))
        for track in ("actual", "filtered", "shadow", "hold"):
            self.assertIn("holdings_only_opening", summary["missing_data"][track])
        self.assertEqual("incomplete", summary["track_status"]["actual"])
        self.assertEqual("unavailable", summary["track_status"]["filtered"])
        report = (out / "report.md").read_text(encoding="utf-8")
        integrity = report.split("## 数据完整性与截止时间", 1)[1].split("## 四轨收益与风险", 1)[0]
        priority = report.split("## 下周唯一最高优先级动作", 1)[1]
        self.assertIn("holdings_only_opening", integrity)
        self.assertIn("holdings_only_opening", priority)
        track_csv = (out / "track-summary.csv").read_text(encoding="utf-8-sig")
        self.assertIn("holdings_only_opening", track_csv)
        self.assertNotIn(PRIVATE_ACCOUNT, report)

    def test_unknown_run_creates_no_output_directory(self) -> None:
        out = self.root / "missing-report"

        with self.assertRaisesRegex(ValueError, "unknown comparison run"):
            write_comparison_reports(self.conn, "missing", out)

        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
