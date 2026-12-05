import csv
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

from investment_ledger.cli import (
    _open_initialized,
    _write_evolution_artifacts,
    _write_json,
    main,
)
from investment_ledger.db import SCHEMA_VERSION
from investment_ledger.comparison_reports import write_comparison_reports
from investment_ledger.scoring import load_scoring_config


@dataclass(frozen=True)
class _EvolutionResultFixture:
    observations_created: int = 1
    candidates_created: int = 0
    testing_updated: int = 0
    mature_samples: int = 0
    pending_samples: int = 1
    recommendations: tuple[object, ...] = ()


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = self.root / "ledger.sqlite3"
        self.rules = Path(__file__).parents[1] / "config" / "rules-v1.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        stdout = StringIO()
        stderr = StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(list(args))
        return code, stdout.getvalue(), stderr.getvalue()

    def write_csv(self, name: str, fields: list[str], rows: list[dict]) -> Path:
        path = self.root / name
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        return path

    def assert_json_success(self, result: tuple[int, str, str]) -> dict[str, object]:
        code, output, error = result
        self.assertEqual(0, code, error)
        self.assertEqual("", error)
        payload = json.loads(output)
        self.assertIsInstance(payload, dict)
        self.assertEqual(output.strip(), json.dumps(payload, ensure_ascii=False, sort_keys=True))
        return payload

    def test_write_json_cleans_temporary_files_after_serialization_or_publish_failure(self) -> None:
        output_dir = self.root / "json-faults"
        target = output_dir / "output.json"

        with self.assertRaises(TypeError):
            _write_json(target, object())
        self.assertEqual([], list(output_dir.iterdir()))

        with patch(
            "investment_ledger.cli.os.replace",
            side_effect=OSError("simulated json publish failure"),
        ):
            with self.assertRaisesRegex(OSError, "simulated json publish failure"):
                _write_json(target, {"status": "ready"})
        self.assertEqual([], list(output_dir.iterdir()))

    def test_evolution_artifacts_roll_back_as_a_pair_on_publish_failure(self) -> None:
        target = self.root / "evolution.json"
        markdown = target.with_suffix(".md")
        target.write_text("old-json\n", encoding="utf-8")
        markdown.write_text("old-markdown\n", encoding="utf-8")
        real_replace = __import__("os").replace
        failed = False

        def fail_second_publish(source, destination):
            nonlocal failed
            source_path = Path(source)
            destination_path = Path(destination)
            if (
                destination_path.resolve() == markdown.resolve()
                and ".backup." not in source_path.name
                and not failed
            ):
                failed = True
                raise OSError("simulated markdown publish failure")
            return real_replace(source, destination)

        with patch("investment_ledger.cli.os.replace", side_effect=fail_second_publish):
            with self.assertRaisesRegex(OSError, "simulated markdown publish failure"):
                _write_evolution_artifacts(target, {"mature_samples": 0})

        self.assertEqual("old-json\n", target.read_text(encoding="utf-8"))
        self.assertEqual("old-markdown\n", markdown.read_text(encoding="utf-8"))
        self.assertEqual(
            {"evolution.json", "evolution.md"},
            {path.name for path in self.root.iterdir()},
        )

    def test_open_initialized_closes_connection_when_validation_raises(self) -> None:
        class ConnectionFixture:
            closed = False

            def close(self) -> None:
                self.closed = True

        conn = ConnectionFixture()
        with (
            patch("investment_ledger.cli.connect", return_value=conn),
            patch(
                "investment_ledger.cli.validate_schema",
                side_effect=RuntimeError("validation fault"),
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "validation fault"):
                _open_initialized(str(self.db))
        self.assertTrue(conn.closed)

    def test_init_and_validate_commands(self) -> None:
        code, output, error = self.run_cli("init", "--db", str(self.db))
        self.assertEqual(0, code, error)
        self.assertTrue(self.db.exists())
        self.assertIn(f"schema_version={SCHEMA_VERSION}", output)

        code, output, error = self.run_cli("validate", "--db", str(self.db))
        self.assertEqual(0, code, error)
        self.assertIn("status=ok", output)

    def test_backtest_synthetic_command_writes_framework_reports(self) -> None:
        output_dir = self.root / "backtest"
        code, output, error = self.run_cli(
            "backtest", "synthetic", "--out", str(output_dir)
        )
        self.assertEqual(0, code, error)
        self.assertEqual("", error)
        payload = json.loads(output)
        self.assertEqual("success", payload["status"])
        self.assertTrue((output_dir / "backtest.json").exists())
        self.assertTrue((output_dir / "backtest.md").exists())

    def test_backtest_audit_command_does_not_expose_private_rows(self) -> None:
        import sqlite3

        db = self.root / "legacy.sqlite3"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE trades(account_id TEXT, trade_date TEXT)")
        conn.execute("CREATE TABLE market_prices(symbol TEXT, trade_date TEXT)")
        conn.commit()
        conn.close()
        output_dir = self.root / "audit"
        code, output, error = self.run_cli(
            "backtest", "audit-ledger", "--db", str(db), "--out", str(output_dir)
        )
        self.assertEqual(0, code, error)
        self.assertEqual("", error)
        payload = json.loads(output)
        self.assertIn("DATA_NO_MACRO_HISTORY", {item["code"] for item in payload["issues"]})
        self.assertNotIn("account_id", output)
        self.assertNotIn(str(db.resolve()), output)
        saved = json.loads((output_dir / "ledger-audit.json").read_text(encoding="utf-8"))
        self.assertEqual(payload, saved)

    def test_backtest_input_audit_command_uses_sandbox(self) -> None:
        self.assertEqual(0, self.run_cli("init", "--db", str(self.db))[0])
        holdings = self.write_csv(
            "holdings.csv",
            [
                "证券名称", "证券代码", "可用数量", "当前数量", "成本价", "市值价",
                "市值", "融资负债数量", "融资负债金额", "市场",
            ],
            [{
                "证券名称": "测试股份", "证券代码": "601567", "可用数量": "100",
                "当前数量": "100", "成本价": "10", "市值价": "11", "市值": "1100",
                "融资负债数量": "0", "融资负债金额": "0", "市场": "上海",
            }],
        )
        output_dir = self.root / "input-audit"
        code, output, error = self.run_cli(
            "backtest", "input-audit", "--db", str(self.db),
            "--holdings", str(holdings), "--as-of", "2026-08-23",
            "--out", str(output_dir),
        )
        self.assertEqual(0, code, error)
        self.assertEqual("", error)
        payload = json.loads(output)
        self.assertTrue(payload["sandbox_only"])
        self.assertEqual("unverified", payload["holdings"]["verification_status"])
        self.assertFalse(payload["ready_for_full_backtest"])
        self.assertTrue((output_dir / "input-audit.json").exists())

    def test_industry_profile_cli(self) -> None:
        code, output, error = self.run_cli(
            "industry-profile",
            "--industry",
            "AI",
            "--stock-type",
            "growth",
            "--json",
        )
        self.assertEqual(0, code, error)
        self.assertEqual("", error)
        payload = json.loads(output)
        self.assertEqual("resolved", payload["status"])
        self.assertEqual("technology_growth", payload["profile_id"])
        self.assertIn("required_evidence", payload)
        self.assertIn("template_sha256", payload)
        self.assertFalse(self.db.exists())

        code, output, error = self.run_cli(
            "industry-profile",
            "--industry",
            "未知行业",
            "--stock-type",
            "growth",
            "--json",
        )
        self.assertNotEqual(0, code)
        self.assertEqual("unknown_industry", json.loads(output)["status"])
        self.assertIn("unknown_industry", error)
        self.assertFalse(self.db.exists())

        code, output, error = self.run_cli(
            "industry-profile",
            "--industry",
            "银行",
            "--stock-type",
            "growth",
            "--json",
        )
        self.assertNotEqual(0, code)
        self.assertEqual("incompatible_stock_type", json.loads(output)["status"])
        self.assertIn("incompatible_stock_type", error)

        code, output, error = self.run_cli("industry-profile", "--list", "--json")
        self.assertEqual(0, code, error)
        profiles = json.loads(output)["profiles"]
        self.assertEqual(6, len(profiles))
        self.assertEqual(
            sorted(item["profile_id"] for item in profiles),
            [item["profile_id"] for item in profiles],
        )

        code, output, error = self.run_cli(
            "industry-profile", "--industry", "AI", "--stock-type", "growth"
        )
        self.assertEqual(0, code, error)
        self.assertIn("technology_growth", output)
        self.assertEqual("", error)

        explicit_config = self.root / "profiles.json"
        explicit_config.write_text(
            (Path(__file__).parents[1] / "config" / "industry-profiles-v1.json").read_text(
                encoding="utf-8"
            ),
            encoding="utf-8",
        )
        code, output, error = self.run_cli(
            "industry-profile",
            "--config",
            str(explicit_config),
            "--industry",
            "银行",
            "--stock-type",
            "value",
            "--json",
        )
        self.assertEqual(0, code, error)
        self.assertEqual("bank_financial", json.loads(output)["profile_id"])

    def test_failed_command_returns_nonzero_without_success_output(self) -> None:
        self.assertEqual(0, self.run_cli("init", "--db", str(self.db))[0])
        code, output, error = self.run_cli(
            "import",
            "--db",
            str(self.db),
            "--account",
            "a1",
            "--broker",
            "legacy",
            "--file",
            str(self.root / "missing.csv"),
        )
        self.assertNotEqual(0, code)
        self.assertEqual("", output)
        self.assertIn("does not exist", error)

    def test_end_to_end_cli_generates_six_audit_outputs(self) -> None:
        self.assertEqual(0, self.run_cli("init", "--db", str(self.db))[0])
        trades = self.write_csv(
            "trades.csv",
            [
                "dt",
                "date",
                "symbol",
                "name",
                "biz",
                "trade_class",
                "成交数量_num",
                "成交价格_num",
                "清算金额_num",
                "approx_debt_before",
                "approx_debt_after",
            ],
            [
                {
                    "dt": "2026-01-02 09:35:00",
                    "date": "2026-01-02",
                    "symbol": "000001",
                    "name": "A",
                    "biz": "普通买入",
                    "trade_class": "成长",
                    "成交数量_num": "50",
                    "成交价格_num": "10",
                    "清算金额_num": "-500",
                    "approx_debt_before": "0",
                    "approx_debt_after": "0",
                }
            ],
        )
        prices = self.write_csv(
            "prices.csv",
            ["symbol", "date", "open", "high", "low", "close", "volume", "source"],
            [
                {
                    "symbol": "000001",
                    "date": "2026-01-02",
                    "open": "10",
                    "high": "10",
                    "low": "10",
                    "close": "10",
                    "volume": "1000",
                    "source": "fixture_qfq",
                }
            ],
        )
        classes = self.write_csv(
            "classifications.csv",
            [
                "symbol",
                "valid_from",
                "valid_to",
                "stock_type",
                "framework_bucket",
                "industry",
                "industry_chain",
                "profit_driver",
                "trade_risk",
                "verification_status",
                "source",
            ],
            [
                {
                    "symbol": "000001",
                    "valid_from": "2025-01-01",
                    "valid_to": "",
                    "stock_type": "value",
                    "framework_bucket": "true_growth",
                    "industry": "bank",
                    "industry_chain": "finance",
                    "profit_driver": "spread",
                    "trade_risk": "low",
                    "verification_status": "verified",
                    "source": "fixture",
                }
            ],
        )
        initial = self.root / "initial.json"
        initial.write_text(
            json.dumps(
                {
                    "cash": "10000",
                    "debt": "0",
                    "as_of_date": "2026-01-01",
                    "state_verified": True,
                    "positions": {},
                }
            ),
            encoding="utf-8",
        )

        for args in (
            ("import", "--account", "a1", "--broker", "legacy", "--file", str(trades)),
            ("import-prices", "--file", str(prices)),
            ("classify", "--file", str(classes)),
        ):
            code, _, error = self.run_cli(args[0], "--db", str(self.db), *args[1:])
            self.assertEqual(0, code, error)

        out = self.root / "report"
        code, output, error = self.run_cli(
            "replay",
            "--db",
            str(self.db),
            "--account",
            "a1",
            "--from",
            "2026-01-02",
            "--to",
            "2026-01-02",
            "--rules",
            str(self.rules),
            "--initial-state",
            str(initial),
            "--sample-label",
            "out_of_sample",
            "--out",
            str(out),
        )
        self.assertEqual(0, code, error)
        expected = {
            "run-summary.json",
            "scenario-summary.csv",
            "daily-equity.csv",
            "replay-events.csv",
            "risk-snapshots.csv",
            "report.md",
        }
        self.assertEqual(expected, {path.name for path in out.iterdir()})
        summary = json.loads((out / "run-summary.json").read_text(encoding="utf-8"))
        self.assertEqual(4, len(summary["scenarios"]))
        self.assertIn(summary["run_id"], output)
        report = (out / "report.md").read_text(encoding="utf-8")
        self.assertIn("数据完整性", report)
        self.assertIn("规则版本", report)

        rebuilt = self.root / "rebuilt-state.json"
        code, _, error = self.run_cli(
            "rebuild",
            "--db",
            str(self.db),
            "--account",
            "a1",
            "--from",
            "2026-01-02",
            "--as-of",
            "2026-01-02",
            "--initial-state",
            str(initial),
            "--out",
            str(rebuilt),
        )
        self.assertEqual(0, code, error)
        rebuilt_payload = json.loads(rebuilt.read_text(encoding="utf-8"))
        self.assertEqual("50", rebuilt_payload["positions"]["000001"]["quantity"])
        self.assertTrue(rebuilt_payload["actual_fidelity_complete"])

        risk_output = self.root / "risk.json"
        code, _, error = self.run_cli(
            "risk-check",
            "--db",
            str(self.db),
            "--state",
            str(rebuilt),
            "--as-of",
            "2026-01-02",
            "--rules",
            str(self.rules),
            "--out",
            str(risk_output),
        )
        self.assertEqual(0, code, error)
        risk_payload = json.loads(risk_output.read_text(encoding="utf-8"))
        self.assertEqual("green", risk_payload["status"])
        self.assertEqual([], risk_payload["reason_codes"])
        self.assertTrue(risk_payload["state_fidelity_complete"])
        self.assertTrue(risk_payload["reliable_for_execution"])

    def test_unverified_initial_state_cannot_produce_reliable_replay(self) -> None:
        self.assertEqual(0, self.run_cli("init", "--db", str(self.db))[0])
        conn = sqlite3.connect(self.db)
        try:
            conn.execute(
                "INSERT INTO accounts(account_id, broker, created_at) VALUES(?, ?, ?)",
                ("a1", "fixture", "2026-01-01T00:00:00+00:00"),
            )
            conn.execute(
                "INSERT INTO instruments(symbol, exchange, name) VALUES(?, ?, ?)",
                ("000001", "SZ", "A"),
            )
            conn.execute(
                "INSERT INTO market_prices(symbol, trade_date, high, low, close, source) "
                "VALUES(?, ?, ?, ?, ?, ?)",
                ("000001", "2026-01-02", "10", "10", "10", "fixture"),
            )
            conn.commit()
        finally:
            conn.close()
        initial = self.root / "unverified-initial.json"
        initial.write_text(
            json.dumps(
                {
                    "cash": "10000",
                    "debt": "0",
                    "as_of_date": "2026-01-01",
                    "state_verified": False,
                    "positions": {},
                }
            ),
            encoding="utf-8",
        )
        out = self.root / "unverified-report"

        code, _, error = self.run_cli(
            "replay",
            "--db",
            str(self.db),
            "--account",
            "a1",
            "--from",
            "2026-01-02",
            "--to",
            "2026-01-02",
            "--rules",
            str(self.rules),
            "--initial-state",
            str(initial),
            "--sample-label",
            "out_of_sample",
            "--out",
            str(out),
        )

        self.assertEqual(0, code, error)
        summary = json.loads((out / "run-summary.json").read_text(encoding="utf-8"))
        self.assertEqual("incomplete", summary["status"])
        self.assertFalse(summary["initial_state_verified"])
        self.assertFalse(summary["initial_state_complete"])
        self.assertEqual("", summary["scenarios"]["actual"]["total_return"])
        self.assertEqual("", summary["scenarios"]["actual"]["max_drawdown"])

    def test_operational_import_freeze_prepare_and_decision_commands_emit_json(self) -> None:
        self.assertEqual(0, self.run_cli("init", "--db", str(self.db))[0])
        holdings = self.write_csv(
            "holdings.csv",
            [
                "证券名称", "证券代码", "可用数量", "当前数量", "成本价", "市值价",
                "市值", "融资负债数量", "融资负债金额", "市场", "股东账号",
            ],
            [{
                "证券名称": "Alpha", "证券代码": "000001", "可用数量": "10",
                "当前数量": "10", "成本价": "10", "市值价": "10", "市值": "100",
                "融资负债数量": "0", "融资负债金额": "0", "市场": "深圳",
                "股东账号": "GF-CLI-PRIVATE-ID",
            }],
        )
        summary = self.root / "summary.json"
        summary.write_text(
            json.dumps({
                "net_asset": "110", "cash": "10", "debt": "0",
                "stock_market_value": "100", "maintenance_ratio": "3",
                "state_verified": True,
            }),
            encoding="utf-8",
        )
        payload = self.assert_json_success(self.run_cli(
            "import-holdings", "--db", str(self.db), "--account", "a1", "--broker", "gf",
            "--file", str(holdings), "--as-of", "2026-08-08", "--summary", str(summary),
        ))
        self.assertEqual("verified", payload["verification_status"])
        self.assertNotIn("account_id", payload)
        self.assertNotIn("GF-CLI-PRIVATE-ID", json.dumps(payload))

        statement = self.write_csv(
            "statement.csv",
            [
                "发生日期", "发生时间", "业务名称", "证券代码", "证券名称", "发生数量",
                "发生金额", "每股红利", "送股比例", "流水号", "资金账号",
            ],
            [{
                "发生日期": "2026-08-08", "发生时间": "09:00:00", "业务名称": "银行转证券",
                "证券代码": "", "证券名称": "", "发生数量": "", "发生金额": "10",
                "每股红利": "", "送股比例": "", "流水号": "event-1", "资金账号": "GF-CLI-PRIVATE-ID",
            }],
        )
        statement_payload = self.assert_json_success(self.run_cli(
            "import-statement", "--db", str(self.db), "--account", "a1", "--broker", "gf",
            "--file", str(statement),
        ))
        self.assertEqual(1, statement_payload["external_deposits"])

        classes = self.write_csv(
            "classifications-new.csv",
            [
                "symbol", "valid_from", "valid_to", "stock_type", "framework_bucket",
                "industry", "industry_chain", "profit_driver", "trade_risk",
                "verification_status", "source",
            ],
            [{
                "symbol": "000001", "valid_from": "2020-01-01", "valid_to": "",
                "stock_type": "value", "framework_bucket": "quality", "industry": "bank",
                "industry_chain": "finance", "profit_driver": "spread", "trade_risk": "low",
                "verification_status": "verified", "source": "fixture",
            }],
        )
        self.assertEqual(
            0,
            self.run_cli("classify", "--db", str(self.db), "--file", str(classes))[0],
        )
        watchlist = self.root / "watchlist.md"
        watchlist.write_text(
            "---\nupdated: 2026-08-08\n---\n\n## 股票池漏斗\n"
            "| 阶段 | 标的 |\n| --- | --- |\n| 观察 | Alpha `000001` |\n",
            encoding="utf-8",
        )
        config = Path(__file__).parents[1] / "config" / "comparison-v1.json"
        calendar = self.write_csv("sessions.csv", ["exchange","trade_date","is_open"],
                                  [{"exchange":"SSE", "trade_date":"2026-08-11", "is_open":"1"}])
        result = self.assert_json_success(self.run_cli("import-calendar", "--db", str(self.db), "--file", str(calendar),
                                                      "--source", "synthetic-calendar", "--verification-status", "verified"))
        self.assertEqual({"rows": 1, "verification_status": "verified"}, result)
        with patch("investment_ledger.universe._utc_now", return_value="2026-08-09T12:00:00Z"):
            universe_payload = self.assert_json_success(self.run_cli(
                "freeze-universe", "--db", str(self.db), "--account", "a1",
                "--week-start", "2026-08-10", "--cutoff", "2026-08-08T20:00:00+08:00",
                "--holdings-as-of", "2026-08-08", "--watchlist", str(watchlist),
                "--config", str(config),
            ))
        context_path = self.root / "decision-context.json"
        with patch("investment_ledger.cli.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime.fromisoformat("2026-08-10T01:00:00+00:00")
            context_payload = self.assert_json_success(self.run_cli(
                "prepare-decisions", "--db", str(self.db), "--universe-id",
                str(universe_payload["snapshot_id"]), "--as-of", "2026-08-10",
                "--next-session", "2026-08-11", "--rules", str(self.rules),
                "--out", str(context_path),
            ))
        self.assertEqual(str(context_path.resolve()), context_payload["output"])
        self.assertTrue(context_path.exists())

        packet = self.root / "decision-packet.json"
        packet.write_text(json.dumps({
            "schema_version": 1,
            "as_of_date": "2026-08-10",
            "cutoff_ts": "2026-08-10T15:00:00+08:00",
            "execution_cutoff_ts": "2026-08-11T09:15:00+08:00",
            "next_session_date": "2026-08-11",
            "universe_snapshot_id": universe_payload["snapshot_id"],
            "rule_id": context_path.exists() and context_payload["rule_id"],
            "intent_source": "model",
            "model": {"provider": "fixture", "id": "fixture", "settings": {}},
            "tracks": ["shadow"],
            "evidence": [],
            "orders": [],
        }), encoding="utf-8")
        with patch("investment_ledger.app.ports.SystemClock.now", return_value=datetime.fromisoformat("2026-08-10T08:00:00+00:00")):
            decision_payload = self.assert_json_success(self.run_cli(
                "freeze-decisions", "--db", str(self.db), "--file", str(packet),
                "--received-at", "2026-08-10T16:00:00+08:00",
            ))
        self.assertEqual("ready", decision_payload["status"])

    def test_compare_weekly_score_and_json_validation_commands(self) -> None:
        self.assertEqual(0, self.run_cli("init", "--db", str(self.db))[0])
        rules_payload = json.loads(self.rules.read_text(encoding="utf-8"))
        from investment_ledger.risk import load_rules

        rules = load_rules(self.rules)
        conn = sqlite3.connect(self.db)
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute(
                "INSERT INTO accounts(account_id, broker, created_at) VALUES('a1', 'fixture', '2026-08-01T00:00:00+00:00')"
            )
            conn.execute(
                "INSERT INTO rule_versions(rule_id, rules_json, rules_sha256, created_at) VALUES(?, ?, ?, ?)",
                (rules.rule_id, json.dumps(rules_payload), rules.content_sha256, "2026-08-01T00:00:00+00:00"),
            )
            for day in ("2026-08-10", "2026-08-11"):
                conn.execute(
                    "INSERT INTO account_snapshots(account_id, as_of_date, net_asset, cash, debt, "
                    "stock_market_value, source_batch_id, verification_status, verification_reasons_json, "
                    "reconciliation_tolerance) VALUES('a1', ?, '100', '100', '0', '0', NULL, "
                    "'verified', '[]', '1.00')",
                    (day,),
                )
            conn.execute(
                "INSERT INTO universe_snapshots(snapshot_id, week_start, cutoff_ts, account_id, holdings_as_of, "
                "source_hashes_json, content_sha256, schema_version, verification_status, created_at) VALUES(" 
                "'u1', '2026-08-10', '2026-08-10T15:00:00+08:00', 'a1', '2026-08-10', "
                "'{}', 'universe-sha', '1', 'verified', '2026-08-10T15:00:00+08:00')"
            )
            conn.commit()
        finally:
            conn.close()

        comparison_config = Path(__file__).parents[1] / "config" / "comparison-v1.json"
        compare_payload = self.assert_json_success(self.run_cli(
            "compare", "--db", str(self.db), "--account", "a1", "--from", "2026-08-11",
            "--to", "2026-08-11", "--opening-snapshot", "2026-08-10",
            "--universe-id", "u1", "--rules", str(self.rules), "--config", str(comparison_config),
            "--sample-label", "forward", "--trading-dates", "2026-08-11",
        ))
        scoring = Path(__file__).parents[1] / "config" / "scoring-v1.json"
        out = self.root / "comparison-report"
        journal = self.root / "weekly.md"
        scoring_config = load_scoring_config(scoring)
        received: dict[str, object] = {}

        def write_reports_fixture(conn, run_id, out_dir, **kwargs):
            received.update(kwargs)
            return write_comparison_reports(conn, run_id, out_dir, **kwargs)

        with patch(
            "investment_ledger.cli.write_comparison_reports",
            side_effect=write_reports_fixture,
        ):
            score_payload = self.assert_json_success(self.run_cli(
                "weekly-score", "--db", str(self.db), "--run-id", str(compare_payload["run_id"]),
                "--scoring", str(scoring), "--out", str(out), "--journal", str(journal),
            ))
        self.assertEqual(compare_payload["run_id"], score_payload["run_id"])
        self.assertEqual(7, len(score_payload["files"]))
        self.assertEqual(scoring_config.scoring_sha256, received["scoring_sha256"])
        self.assertEqual(journal, Path(received["journal_path"]))
        self.assertEqual((out / "report.md").read_text(encoding="utf-8"), journal.read_text(encoding="utf-8"))

        validation = self.assert_json_success(self.run_cli(
            "validate", "--db", str(self.db), "--json",
        ))
        self.assertEqual("ok", validation["status"])
        self.assertEqual([], validation["problems"])

    def test_compare_rejects_noncanonical_explicit_trading_dates_without_success_json(self) -> None:
        self.assertEqual(0, self.run_cli("init", "--db", str(self.db))[0])
        config = Path(__file__).parents[1] / "config" / "comparison-v1.json"
        code, output, error = self.run_cli(
            "compare", "--db", str(self.db), "--account", "a1", "--from", "2026-08-11",
            "--to", "2026-08-12", "--opening-snapshot", "2026-08-10",
            "--universe-id", "u1", "--rules", str(self.rules), "--config", str(config),
            "--sample-label", "forward", "--trading-dates", "2026-08-12,2026-08-11",
        )
        self.assertNotEqual(0, code)
        self.assertEqual("", output)
        self.assertIn("sorted and unique", error)

    def test_compare_rejects_noncanonical_calendar_date_forms_before_core(self) -> None:
        self.assertEqual(0, self.run_cli("init", "--db", str(self.db))[0])
        config = Path(__file__).parents[1] / "config" / "comparison-v1.json"
        base = [
            "compare", "--db", str(self.db), "--account", "a1",
            "--from", "2026-08-11", "--to", "2026-08-12",
            "--opening-snapshot", "2026-08-10", "--universe-id", "u1",
            "--rules", str(self.rules), "--config", str(config),
            "--sample-label", "forward",
            "--trading-dates", "2026-08-11,2026-08-12",
        ]
        invalid_cases = (
            ("--from", "20260811"),
            ("--from", "2026-W33-2"),
            ("--to", "20260812"),
            ("--to", "2026-W33-3"),
            ("--opening-snapshot", "20260810"),
            ("--opening-snapshot", "2026-W33-1"),
            ("--trading-dates", "20260811,2026-08-12"),
            ("--trading-dates", "2026-W33-2,2026-08-12"),
        )

        for option, value in invalid_cases:
            with self.subTest(option=option, value=value):
                args = list(base)
                args[args.index(option) + 1] = value
                with patch("investment_ledger.cli.run_comparison") as core:
                    code, output, error = self.run_cli(*args)
                self.assertNotEqual(0, code)
                self.assertEqual("", output)
                self.assertIn("canonical YYYY-MM-DD", error)
                core.assert_not_called()

    def test_json_validation_fails_closed_for_invalid_shadow_balance(self) -> None:
        self.assertEqual(0, self.run_cli("init", "--db", str(self.db))[0])
        conn = sqlite3.connect(self.db)
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute(
                "INSERT INTO accounts(account_id, broker, created_at) VALUES('a1', 'fixture', '2026-08-01T00:00:00+00:00')"
            )
            conn.execute(
                "INSERT INTO rule_versions(rule_id, rules_json, rules_sha256, created_at) "
                "VALUES('r1', '{}', 'rule-sha', '2026-08-01T00:00:00+00:00')"
            )
            conn.execute(
                "INSERT INTO universe_snapshots(snapshot_id, week_start, cutoff_ts, account_id, "
                "holdings_as_of, source_hashes_json, content_sha256, schema_version, "
                "verification_status, created_at) VALUES(" 
                "'u1', '2026-08-10', '2026-08-10T15:00:00+08:00', 'a1', '2026-08-10', "
                "'{}', 'universe-sha', '1', 'verified', '2026-08-10T15:00:00+08:00')"
            )
            conn.execute(
                "INSERT INTO comparison_runs(run_id, account_id, date_from, date_to, "
                "opening_snapshot_date, opening_state_json, opening_state_sha256, universe_snapshot_id, "
                "rule_id, cost_model_json, input_sha256, sample_label, status, started_at) VALUES(" 
                "'run-invalid', 'a1', '2026-08-11', '2026-08-11', '2026-08-10', '{}', "
                "'opening-sha', 'u1', 'r1', '{}', 'input-sha', 'forward', 'incomplete', "
                "'2026-08-11T08:00:00+00:00')"
            )
            conn.execute(
                "INSERT INTO comparison_daily_portfolios(run_id, track, trade_date, cash, debt, "
                "market_value, net_asset, external_flow, complete, missing_data_json) VALUES(" 
                "'run-invalid', 'shadow', '2026-08-11', '-1', '0', '0', '0', '0', 0, '[]')"
            )
            conn.commit()
        finally:
            conn.close()

        code, output, error = self.run_cli(
            "validate", "--db", str(self.db), "--json",
        )

        self.assertNotEqual(0, code)
        self.assertEqual("", output)
        self.assertIn("invalid_shadow_cash_or_debt", error)

    def test_validation_allows_audited_nonexecutable_shadow_order_outside_universe(self) -> None:
        self.assertEqual(0, self.run_cli("init", "--db", str(self.db))[0])
        conn = sqlite3.connect(self.db)
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute(
                "INSERT INTO accounts(account_id, broker, created_at) VALUES('a1', 'fixture', '2026-08-01T00:00:00+00:00')"
            )
            conn.execute(
                "INSERT INTO instruments(symbol, exchange, name) VALUES('000001', 'SZ', 'Alpha')"
            )
            conn.execute(
                "INSERT INTO rule_versions(rule_id, rules_json, rules_sha256, created_at) "
                "VALUES('r1', '{}', 'rule-sha', '2026-08-01T00:00:00+00:00')"
            )
            conn.execute(
                "INSERT INTO universe_snapshots(snapshot_id, week_start, cutoff_ts, account_id, holdings_as_of, "
                "source_hashes_json, content_sha256, schema_version, verification_status, created_at) VALUES(" 
                "'u1', '2026-08-10', '2026-08-10T15:00:00+08:00', 'a1', '2026-08-10', "
                "'{}', 'universe-sha', '1', 'verified', '2026-08-10T15:00:00+08:00')"
            )
            conn.execute(
                "INSERT INTO universe_members(snapshot_id, symbol, name, stage, source, eligible, "
                "classification_status, exclusion_reason) VALUES(" 
                "'u1', '000001', 'Alpha', 'watch', 'fixture', 0, 'unverified', 'classification_unverified')"
            )
            conn.execute(
                "INSERT INTO decision_batches(batch_id, as_of_date, cutoff_ts, execution_cutoff_ts, "
                "next_session_date, universe_snapshot_id, rule_id, intent_source, generation_json, "
                "input_sha256, output_sha256, schema_version, verification_status, status, created_at) VALUES(" 
                "'b1', '2026-08-10', '2026-08-10T15:00:00+08:00', '2026-08-11T09:15:00+08:00', "
                "'2026-08-11', 'u1', 'r1', 'model', '{\"tracks\":[\"shadow\"]}', 'in', 'out', "
                "'1', 'unverified', 'ready', '2026-08-10T16:00:00+08:00')"
            )
            conn.execute(
                "INSERT INTO decision_orders(decision_id, batch_id, track, sequence_no, symbol, action, "
                "trade_type, permission, valid_from, valid_until, reason_codes_json, "
                "evidence_snapshot_ids_json, verification_status) VALUES(" 
                "'d1', 'b1', 'shadow', 1, '000001', 'buy', 'swing', 'unverified', "
                "'2026-08-11', '2026-08-11', '[\"outside_frozen_universe\"]', '[]', 'unverified')"
            )
            conn.execute(
                "INSERT INTO decision_active_slots(as_of_date, track, batch_id) "
                "VALUES('2026-08-10', 'shadow', 'b1')"
            )
            conn.commit()
        finally:
            conn.close()

        payload = self.assert_json_success(self.run_cli(
            "validate", "--db", str(self.db), "--json",
        ))

        self.assertEqual(0, payload["checks"]["shadow_universe_violations"])

    def test_evolve_strict_loads_and_records_scoring_config_identity(self) -> None:
        self.assertEqual(0, self.run_cli("init", "--db", str(self.db))[0])
        scoring_path = Path(__file__).parents[1] / "config" / "scoring-v1.json"
        scoring = load_scoring_config(scoring_path)
        output_path = self.root / "evolution.json"
        module = ModuleType("investment_ledger.evolution")
        received: dict[str, object] = {}

        def evaluate_fixture(conn, through, *, scoring_sha256=None):
            received["through"] = through
            received["scoring_sha256"] = scoring_sha256
            return _EvolutionResultFixture()

        module.evaluate_rule_evolution = evaluate_fixture

        with patch.dict(sys.modules, {"investment_ledger.evolution": module}):
            stdout_payload = self.assert_json_success(self.run_cli(
                "evolve", "--db", str(self.db), "--through", "2026-08-08",
                "--scoring", str(scoring_path), "--out", str(output_path),
            ))

        self.assertEqual("2026-08-08", received["through"])
        self.assertEqual(scoring.scoring_sha256, received["scoring_sha256"])
        artifact = json.loads(output_path.read_text(encoding="utf-8"))
        markdown_path = output_path.with_suffix(".md")
        markdown = markdown_path.read_text(encoding="utf-8")
        for payload in (stdout_payload, artifact):
            self.assertEqual(scoring.scoring_sha256, payload["scoring_sha256"])
            self.assertEqual(scoring.version, payload["scoring_version"])
            self.assertNotIn("account_id", payload)
        self.assertEqual(str(markdown_path.resolve()), stdout_payload["markdown_output"])
        self.assertIn("mature samples", markdown.casefold())
        self.assertIn("pending samples", markdown.casefold())
        self.assertIn("forward evidence", markdown.casefold())
        self.assertIn("in-sample evidence", markdown.casefold())
        self.assertIn("insufficient evidence", markdown.casefold())

    def test_evolve_invalid_or_missing_scoring_config_fails_before_core(self) -> None:
        self.assertEqual(0, self.run_cli("init", "--db", str(self.db))[0])
        invalid = self.root / "invalid-scoring.json"
        invalid.write_text("{}", encoding="utf-8")
        for index, scoring_path in enumerate((invalid, self.root / "missing-scoring.json")):
            with self.subTest(index=index):
                output_path = self.root / f"evolution-{index}.json"
                code, output, error = self.run_cli(
                    "evolve", "--db", str(self.db), "--through", "2026-08-08",
                    "--scoring", str(scoring_path), "--out", str(output_path),
                )
                self.assertNotEqual(0, code)
                self.assertEqual("", output)
                self.assertIn("scoring config", error)
                self.assertFalse(output_path.exists())

    def test_operating_documentation_covers_comparison_workflow_and_boundaries(self) -> None:
        project_root = Path(__file__).parents[1]
        ledger_readme = (project_root / "docs/cli.md").read_text(encoding="utf-8")
        journal_readme = (project_root / "docs/journal.md").read_text(encoding="utf-8")
        weekly_review = (
            project_root
            / "framework/Investment-System/review/weekly.md"
        ).read_text(encoding="utf-8")

        for command in (
            "import-holdings",
            "import-statement",
            "freeze-universe",
            "prepare-decisions",
            "freeze-decisions",
            "compare",
            "weekly-score",
            "evolve",
            "validate --json",
        ):
            self.assertIn(command, ledger_readme)
        for phrase in (
            "execution-derived-intent",
            "backfill_unverified",
            "forward",
            "not comparable",
        ):
            self.assertIn(phrase, ledger_readme)
        self.assertIn("股东账号", ledger_readme)
        self.assertIn("决策实验室", journal_readme)
        self.assertIn("weekly-comparison.md", weekly_review)


if __name__ == "__main__":
    unittest.main()
