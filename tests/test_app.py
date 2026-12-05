from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from investment_ledger.app import audit, calendar
from investment_ledger.app.commands import decisions as decisions_commands
from investment_ledger.app.commands import evidence as evidence_commands
from investment_ledger.app.commands import imports as imports_commands
from investment_ledger.app.commands import macro as macro_commands
from investment_ledger.app.dto import to_json
from investment_ledger.app.errors import AppError, from_exception
from investment_ledger.app.ports import Actor, FixedClock
from investment_ledger.app.queries import dashboard as dashboard_queries
from investment_ledger.app.queries import health as health_queries
from investment_ledger.app.queries import portfolios as portfolio_queries
from investment_ledger.app.uow import connect_readonly, write_unit
from investment_ledger.db import connect, initialize


TRADES_CSV = (
    "dt,date,symbol,name,biz,trade_class,成交数量_num,成交价格_num,清算金额_num,"
    "approx_debt_before,approx_debt_after\n"
    "2026-01-02 09:35:00,2026-01-02,000001,A,普通买入,成长,50,10,-500,0,0\n"
)

PRICES_CSV = (
    "symbol,date,open,high,low,close,volume,source\n"
    "000001,2026-01-02,10,10,10,10,1000,fixture_qfq\n"
)

CLASSIFICATIONS_CSV = (
    "symbol,valid_from,valid_to,stock_type,framework_bucket,industry,industry_chain,"
    "profit_driver,trade_risk,verification_status,source\n"
    "000001,2025-01-01,,value,true_growth,bank,finance,spread,low,verified,fixture\n"
)


class AppFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "ledger.sqlite3"
        self.conn = connect(self.db_path)
        initialize(self.conn)
        self.actor = Actor("tester")
        self.clock = FixedClock(datetime(2026, 10, 16, 6, 0, tzinfo=timezone.utc))

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def seed_verified_snapshot(self) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO accounts(account_id, broker, created_at) "
                "VALUES('a1', 'fixture', '2026-01-01T00:00:00+00:00')"
            )
            self.conn.execute(
                "INSERT INTO import_batches(batch_id, account_id, broker, source_path, "
                "file_sha256, imported_at, status, source_kind) "
                "VALUES('b1', 'a1', 'fixture', 'fixture.csv', 'h', "
                "'2026-01-02T00:00:00+00:00', 'success', 'holdings')"
            )
            self.conn.execute(
                "INSERT INTO instruments(symbol, exchange, name) VALUES('000001', 'SZ', 'A')"
            )
            self.conn.execute(
                "INSERT INTO account_snapshots(account_id, as_of_date, net_asset, cash, debt, "
                "stock_market_value, source_batch_id, verification_status) "
                "VALUES('a1', '2026-01-02', '10500', '10000', '0', '500', 'b1', 'verified')"
            )
            self.conn.execute(
                "INSERT INTO account_snapshot_positions(account_id, as_of_date, symbol, "
                "source_batch_id, name, quantity, market_value, verification_status) "
                "VALUES('a1', '2026-01-02', '000001', 'b1', 'A', '50', '500', 'verified')"
            )
            self.conn.execute(
                "INSERT INTO market_prices(symbol, trade_date, open, high, low, close, source, ingested_at) "
                "VALUES('000001', '2026-01-02', '10', '10', '10', '10', 'fixture', '2026-01-02T08:00:00Z')"
            )
            self.conn.execute(
                "INSERT INTO instrument_classifications(classification_id, symbol, valid_from, "
                "stock_type, framework_bucket, industry, industry_chain, profit_driver, "
                "verification_status, source, known_at) VALUES('c1', '000001', '2025-01-01', 'value', "
                "'true_growth', 'bank', 'finance', 'spread', 'verified', 'fixture', '2026-01-01T00:00:00Z')"
            )
            self.conn.execute(
                "INSERT INTO rule_versions(rule_id, rules_json, rules_sha256, created_at) "
                "VALUES('rule_fixture', ?, 'rule-hash', '2026-01-01T00:00:00+00:00')",
                (json.dumps({
                    "version": 1,
                    "single_stock_active_limit": "0.08",
                    "industry_active_limit": "0.3",
                    "industry_chain_active_limit": "0.4",
                    "profit_driver_active_limit": "0.3",
                    "profit_driver_absolute_limit": "0.4",
                    "cash_target_min": "0.1",
                    "cash_red_min": "0.05",
                    "stock_to_nav_red_max": "1.0",
                }),),
            )


class WriteUnitTests(AppFixture):
    def test_write_unit_commits_and_rolls_back_atomically(self) -> None:
        with write_unit(self.conn):
            self.conn.execute(
                "INSERT INTO accounts(account_id, broker, created_at) "
                "VALUES('u1', 'fixture', '2026-01-01T00:00:00+00:00')"
            )
        self.assertIsNotNone(self.conn.execute(
            "SELECT 1 FROM accounts WHERE account_id = 'u1'"
        ).fetchone())
        with self.assertRaises(ValueError):
            with write_unit(self.conn):
                self.conn.execute(
                    "INSERT INTO accounts(account_id, broker, created_at) "
                    "VALUES('u2', 'fixture', '2026-01-01T00:00:00+00:00')"
                )
                raise ValueError("boom")
        self.assertIsNone(self.conn.execute(
            "SELECT 1 FROM accounts WHERE account_id = 'u2'"
        ).fetchone())

    def test_readonly_connection_rejects_writes(self) -> None:
        self.seed_verified_snapshot()
        reader = connect_readonly(self.db_path)
        try:
            self.assertIsNotNone(reader.execute(
                "SELECT COUNT(*) FROM accounts"
            ).fetchone())
            with self.assertRaises(Exception):
                reader.execute(
                    "INSERT INTO accounts(account_id, broker, created_at) "
                    "VALUES('x', 'x', 'x')"
                )
        finally:
            reader.close()


class AuditChainTests(AppFixture):
    def test_chain_verifies_and_detects_tampering(self) -> None:
        for index in range(3):
            with write_unit(self.conn):
                audit.record(
                    self.conn,
                    actor=self.actor,
                    action=f"test.action.{index}",
                    subject_type="thing",
                    subject_id=f"t{index}",
                    occurred_at=self.clock.now().isoformat(),
                    detail={"index": index},
                )
        self.assertTrue(audit.verify(self.conn).ok)
        self.conn.execute(
            "UPDATE audit_log SET detail_json = '{\"index\": 99}' WHERE seq = 2"
        )
        self.conn.commit()
        result = audit.verify(self.conn)
        self.assertFalse(result.ok)
        self.assertEqual(2, result.first_bad_seq)

    def test_tail_returns_recent_entries(self) -> None:
        with write_unit(self.conn):
            audit.record(
                self.conn, actor=self.actor, action="a.b", subject_type="t", subject_id="1",
                occurred_at=self.clock.now().isoformat(), detail={"k": "v"},
            )
        entries = audit.tail(self.conn)
        self.assertEqual(1, len(entries))
        self.assertEqual("a.b", entries[0]["action"])
        self.assertEqual({"k": "v"}, entries[0]["detail"])


class CalendarTests(AppFixture):
    def test_import_and_query_trading_days(self) -> None:
        inserted = calendar.import_calendar_csv(
            self.conn,
            "exchange,trade_date,is_open\nSSE,2026-10-16,1\nSSE,2026-10-17,0\n"
            "SSE,2026-10-19,1\nSSE,2026-10-20,1\n".encode("utf-8"),
            source="fixture",
        )
        self.assertEqual(4, inserted)
        self.assertTrue(calendar.is_trading_day(self.conn, date(2026, 10, 16)))
        self.assertFalse(calendar.is_trading_day(self.conn, date(2026, 10, 17)))
        self.assertEqual(
            date(2026, 10, 19),
            calendar.next_trading_day(self.conn, date(2026, 10, 17)),
        )
        self.assertEqual(
            date(2026, 10, 16),
            calendar.latest_trading_day(self.conn, date(2026, 10, 17)),
        )
        status = calendar.calendar_status(self.conn)
        self.assertTrue(status["populated"])
        self.assertTrue(status["calendar_unverified"])

    def test_decision_cutoff_is_15_shanghai(self) -> None:
        cutoff = calendar.decision_cutoff(date(2026, 10, 16))
        self.assertEqual("2026-10-16T15:00:00+08:00", cutoff.isoformat())

    def test_invalid_calendar_rows_are_rejected(self) -> None:
        with self.assertRaises(AppError) as ctx:
            calendar.import_calendar_csv(
                self.conn, "exchange,trade_date,is_open\nSSE,not-a-date,1\n".encode("utf-8"),
                source="fixture",
            )
        self.assertEqual("validation_failed", ctx.exception.code)


class ImportCommandTests(AppFixture):
    def reject_audit_inserts(self) -> None:
        self.conn.execute(
            "CREATE TEMP TRIGGER reject_audit AFTER INSERT ON audit_log "
            "BEGIN SELECT RAISE(ABORT, 'synthetic audit failure'); END"
        )

    def assert_atomic_import(self, run, cmd, action, tables):
        self.reject_audit_inserts()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic audit failure"):
            run(self.conn, self.clock, self.actor, cmd)
        self.assertFalse(self.conn.in_transaction)
        for table in (*tables, "audit_log"):
            self.assertEqual(0, self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], table)

        self.conn.execute("DROP TRIGGER reject_audit")
        first = run(self.conn, self.clock, self.actor, cmd)
        second = run(self.conn, self.clock, self.actor, cmd)
        if isinstance(first, int):
            self.assertEqual((1, 0), (first, second))
        else:
            self.assertFalse(first.duplicate)
            self.assertTrue(second.duplicate)
            self.assertEqual(first.batch_id, second.batch_id)
        for table in tables:
            self.assertEqual(1, self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], table)
        self.assertEqual([action, action], [entry["action"] for entry in audit.tail(self.conn)])
        self.assertTrue(audit.verify(self.conn).ok)

    def test_trade_audit_failure_rolls_back_and_allows_retry(self):
        cmd = imports_commands.ImportTradesCommand("a1", "legacy", "trades.csv", TRADES_CSV.encode())
        self.assert_atomic_import(imports_commands.import_trades, cmd, "import.trades",
                                  ("trades", "import_batches", "accounts", "instruments"))

    def test_price_audit_failure_rolls_back_and_allows_retry(self):
        cmd = imports_commands.ImportPricesCommand("prices.csv", PRICES_CSV.encode())
        self.assert_atomic_import(imports_commands.import_prices, cmd, "import.prices",
                                  ("market_prices", "instruments"))

    def test_classification_audit_failure_rolls_back_and_allows_retry(self):
        cmd = imports_commands.ImportClassificationsCommand(CLASSIFICATIONS_CSV.encode())
        self.assert_atomic_import(imports_commands.import_classifications, cmd, "import.classifications",
                                  ("instrument_classifications", "instruments"))
        first_known = self.conn.execute("SELECT known_at FROM instrument_classifications").fetchone()[0]
        self.assertEqual(self.clock.now().isoformat(), first_known)
        later = FixedClock(datetime(2026, 10, 20, tzinfo=timezone.utc))
        self.assertEqual(0, imports_commands.import_classifications(self.conn, later, self.actor, cmd))
        self.assertEqual(first_known, self.conn.execute("SELECT known_at FROM instrument_classifications").fetchone()[0])

    def test_holdings_audit_failure_rolls_back_and_allows_retry(self):
        data = (
            "证券名称,证券代码,可用数量,当前数量,成本价,市值价,市值,融资负债数量,融资负债金额,市场\n"
            "Fixture,000001,50,50,10,10,500,--,--,深圳\n"
        )
        cmd = imports_commands.ImportHoldingsCommand("a1", "gf", "holdings.csv", data.encode(), "2026-01-02")
        self.assert_atomic_import(imports_commands.import_holdings, cmd, "import.holdings",
                                  ("account_snapshots", "account_snapshot_positions",
                                   "accounts", "instruments", "import_batches"))

    def test_statement_audit_failure_rolls_back_and_allows_retry(self):
        data = (
            "发生日期,业务名称,证券代码,发生金额,流水号\n"
            "2026-01-02,银行转证券,,500,SYNTHETIC-1\n"
            "2026-01-03,红利入账,000001,10,SYNTHETIC-2\n"
        )
        cmd = imports_commands.ImportStatementCommand("a1", "gf", "statement.csv", data.encode())
        self.assert_atomic_import(imports_commands.import_statement, cmd, "import.statements",
                                  ("cash_events", "corporate_actions", "accounts", "instruments", "import_batches"))

    def test_failed_trade_batch_commits_with_its_failure_audit(self):
        self.conn.execute(
            "CREATE TEMP TRIGGER reject_trade AFTER INSERT ON trades "
            "BEGIN SELECT RAISE(ABORT, 'synthetic trade failure'); END"
        )
        cmd = imports_commands.ImportTradesCommand("a1", "legacy", "trades.csv", TRADES_CSV.encode())
        self.reject_audit_inserts()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic audit failure"):
            imports_commands.import_trades(self.conn, self.clock, self.actor, cmd)
        for table in ("accounts", "import_batches", "instruments", "trades", "audit_log"):
            self.assertEqual(0, self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], table)

        self.conn.execute("DROP TRIGGER reject_audit")
        with self.assertRaisesRegex(AppError, "synthetic trade failure") as ctx:
            imports_commands.import_trades(self.conn, self.clock, self.actor, cmd)
        self.assertEqual("validation_failed", ctx.exception.code)
        self.assertFalse(self.conn.in_transaction)
        batch = self.conn.execute("SELECT batch_id, status, imported_rows FROM import_batches").fetchone()
        self.assertEqual(("failed", 0), (batch["status"], batch["imported_rows"]))
        self.assertEqual(0, self.conn.execute("SELECT COUNT(*) FROM instruments").fetchone()[0])
        self.assertEqual(0, self.conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0])
        entry, = audit.tail(self.conn)
        self.assertEqual(("import.trades.failed", batch["batch_id"]), (entry["action"], entry["subject_id"]))

        self.conn.execute("DROP TRIGGER reject_trade")
        retry = imports_commands.import_trades(self.conn, self.clock, self.actor, cmd)
        self.assertFalse(retry.duplicate)
        self.assertEqual(batch["batch_id"], retry.batch_id)
        self.assertTrue(audit.verify(self.conn).ok)

    def test_import_trades_uses_logical_source_and_audits(self) -> None:
        cmd = imports_commands.ImportTradesCommand(
            account_id="a1",
            broker="legacy",
            source_name="trades-2026-10.csv",
            data=TRADES_CSV.encode("utf-8"),
        )
        result = imports_commands.import_trades(self.conn, self.clock, self.actor, cmd)
        self.assertFalse(result.duplicate)
        self.assertEqual(1, result.imported_rows)
        row = self.conn.execute(
            "SELECT source_path, source_name FROM import_batches WHERE batch_id = ?",
            (result.batch_id,),
        ).fetchone()
        self.assertEqual("upload://trades-2026-10.csv", row["source_path"])
        self.assertEqual("trades-2026-10.csv", row["source_name"])
        actions = [row["action"] for row in self.conn.execute(
            "SELECT action FROM audit_log ORDER BY seq"
        )]
        self.assertIn("import.trades", actions)

    def test_duplicate_import_is_idempotent(self) -> None:
        cmd = imports_commands.ImportTradesCommand(
            account_id="a1", broker="legacy", source_name="t.csv",
            data=TRADES_CSV.encode("utf-8"),
        )
        first = imports_commands.import_trades(self.conn, self.clock, self.actor, cmd)
        second = imports_commands.import_trades(self.conn, self.clock, self.actor, cmd)
        self.assertTrue(second.duplicate)
        self.assertEqual(first.batch_id, second.batch_id)

    def test_invalid_import_maps_to_validation_error(self) -> None:
        cmd = imports_commands.ImportTradesCommand(
            account_id="a1", broker="legacy", source_name="bad.csv",
            data=b"dt,date\nnope\n",
        )
        with self.assertRaises(AppError) as ctx:
            imports_commands.import_trades(self.conn, self.clock, self.actor, cmd)
        self.assertEqual("validation_failed", ctx.exception.code)

    def test_error_mapping(self) -> None:
        self.assertEqual("validation_failed", from_exception(ValueError("x")).code)
        self.assertEqual("database_busy", from_exception(TimeoutError("lock")).code)
        self.assertEqual("internal_error", from_exception(RuntimeError("x")).code)


class EvidenceCommandTests(AppFixture):
    def test_record_evidence_creates_snapshot_and_is_idempotent(self) -> None:
        cmd = evidence_commands.RecordEvidenceCommand(
            as_of_date="2026-10-16",
            available_at="2026-10-16T14:00:00+08:00",
            scope_type="account",
            scope_id="a1",
            signal_type="account_gate",
            payload={"status": "green"},
            verification_status="verified",
            source="manual",
            actor=self.actor,
        )
        result = evidence_commands.record_evidence(self.conn, self.clock, cmd)
        self.assertTrue(result.created)
        repeat = evidence_commands.record_evidence(self.conn, self.clock, cmd)
        self.assertFalse(repeat.created)
        self.assertEqual(result.snapshot_id, repeat.snapshot_id)
        row = self.conn.execute(
            "SELECT as_of_date, available_at, payload_json FROM decision_snapshots "
            "WHERE snapshot_id = ?",
            (result.snapshot_id,),
        ).fetchone()
        self.assertEqual("2026-10-16", row["as_of_date"])
        self.assertEqual("2026-10-16T14:00:00+08:00", row["available_at"])
        self.assertEqual({"status": "green"}, json.loads(row["payload_json"]))
        self.assertTrue(audit.verify(self.conn).ok)

    def test_future_evidence_is_rejected(self) -> None:
        cmd = evidence_commands.RecordEvidenceCommand(
            as_of_date="2026-10-16",
            available_at="2026-10-17T14:00:00+08:00",
            scope_type="account",
            scope_id="a1",
            signal_type="account_gate",
            payload={"status": "green"},
            verification_status="verified",
            source="manual",
            actor=self.actor,
        )
        with self.assertRaises(AppError) as ctx:
            evidence_commands.record_evidence(self.conn, self.clock, cmd)
        self.assertEqual("validation_failed", ctx.exception.code)


class MacroCommandTests(AppFixture):
    def test_import_observations_accepts_bytes_and_audits_logical_source(self) -> None:
        data = (
            "period_end,revision,value,published_at,known_at,source_record_id,unit\n"
            "2026-09-30,0,2.1,2026-10-15T09:30:00+08:00,"
            "2026-10-15T09:31:00+08:00,cpi-202609-v0,percent\n"
        ).encode("utf-8")
        result = macro_commands.import_observations(
            self.conn,
            self.clock,
            macro_commands.ImportObservationsCommand(
                series_id="CN_CPI_HEADLINE",
                source_name="macro-cpi.csv",
                data=data,
                actor=self.actor,
                request_id="req_macro_csv",
            ),
        )
        self.assertEqual(1, result.inserted)
        self.assertEqual(0, result.duplicates)
        self.assertEqual(1, self.conn.execute(
            "SELECT COUNT(*) FROM analysis_observations"
        ).fetchone()[0])
        detail = self.conn.execute(
            "SELECT detail_json FROM audit_log WHERE action = 'macro.observations.ingest'"
        ).fetchone()[0]
        self.assertIn("macro-cpi.csv", detail)
        self.assertNotIn("/Users/", detail)

    def test_import_observations_rejects_non_utf8_as_structured_error(self) -> None:
        with self.assertRaises(AppError) as ctx:
            macro_commands.import_observations(
                self.conn,
                self.clock,
                macro_commands.ImportObservationsCommand(
                    series_id="CN_CPI_HEADLINE",
                    source_name="macro-cpi.csv",
                    data=b"\xff\xfe",
                    actor=self.actor,
                ),
            )
        self.assertEqual("macro_validation_failed", ctx.exception.code)

class DecisionCommandTests(AppFixture):
    def _seed_decision_context(self) -> None:
        with self.conn:
            self.conn.executemany("INSERT INTO exchange_calendar(exchange, trade_date, is_open, source, verification_status) "
                                  "VALUES ('SSE', ?, ?, 'fixture', 'verified')",
                                  [('2026-10-17', 0), ('2026-10-18', 0), ('2026-10-19', 1)])
            self.conn.execute(
                "INSERT INTO accounts(account_id, broker, created_at) "
                "VALUES('a1', 'fixture', '2026-01-01T00:00:00+00:00')"
            )
            self.conn.execute(
                "INSERT INTO instruments(symbol, exchange, name) VALUES('000001', 'SZ', 'A')"
            )
            self.conn.execute(
                "INSERT INTO universe_snapshots(snapshot_id, week_start, cutoff_ts, account_id, "
                "holdings_as_of, source_hashes_json, content_sha256, schema_version, "
                "verification_status, created_at) VALUES('universe_fixture', '2026-10-12', "
                "'2026-10-16T15:00:00+08:00', 'a1', '2026-01-02', '{}', 'u-hash', '1', "
                "'verified', '2026-10-12T00:00:00+00:00')"
            )
            self.conn.execute(
                "INSERT INTO universe_members(snapshot_id, symbol, name, stage, source, eligible, "
                "classification_status) VALUES('universe_fixture', '000001', 'A', 'holding', "
                "'fixture', 1, 'verified')"
            )
            self.conn.execute(
                "INSERT INTO rule_versions(rule_id, rules_json, rules_sha256, created_at) "
                "VALUES('rule_fixture', '{\"version\": 1}', 'r-hash', '2026-01-01T00:00:00+00:00')"
            )

    def packet(self) -> bytes:
        return json.dumps({
            "schema_version": 1,
            "as_of_date": "2026-10-16",
            "cutoff_ts": "2026-10-16T15:00:00+08:00",
            "execution_cutoff_ts": "2026-10-19T09:15:00+08:00",
            "next_session_date": "2026-10-19",
            "universe_snapshot_id": "universe_fixture",
            "rule_id": "rule_fixture",
            "intent_source": "model",
            "model": {"provider": "local", "id": "fixture", "settings": {}},
            "evidence": [{
                "scope_type": "account", "scope_id": "a1",
                "signal_type": "account_gate", "payload": {"status": "green"},
                "verification_status": "verified", "source": "fixture",
            }],
            "tracks": ["shadow"],
            "orders": [{
                "track": "shadow", "sequence_no": 1, "symbol": "000001",
                "action": "hold", "trade_type": "swing", "permission": "allowed",
                "valid_from": "2026-10-19", "valid_until": "2026-10-19",
                "reason_codes": ["fixture"], "evidence_indexes": [0],
                "verification_status": "verified",
            }],
        }).encode("utf-8")

    def test_server_clock_is_authoritative_and_audited(self) -> None:
        self._seed_decision_context()
        server_now = FixedClock(datetime(2026, 10, 16, 8, 0, tzinfo=timezone.utc))  # 16:00 +08
        cmd = decisions_commands.FreezeDecisionCommand(
            packet_bytes=self.packet(),
            actor=self.actor,
            client_prepared_at=datetime(2026, 10, 16, 7, 30, tzinfo=timezone.utc),
        )
        result = decisions_commands.freeze_decision(self.conn, server_now, cmd)
        # 16:00 Shanghai > execution cutoff 2026-10-19T09:15+08:00? No — cutoff is Monday.
        # Freeze received 10-16, execution cutoff 10-19: on time.
        self.assertEqual("ready", result.status)
        self.assertFalse(result.late)
        self.assertEqual(server_now.now(), result.received_at)
        row = self.conn.execute(
            "SELECT created_at, decided_by FROM decision_batches WHERE batch_id = ?",
            (result.batch_id,),
        ).fetchone()
        self.assertEqual("tester", row["decided_by"])
        audit_row = self.conn.execute(
            "SELECT action, detail_json FROM audit_log WHERE subject_id = ?",
            (result.batch_id,),
        ).fetchone()
        self.assertEqual("decision.freeze", audit_row["action"])
        self.assertIn("client_prepared_at", audit_row["detail_json"])
        self.assertTrue(audit.verify(self.conn).ok)

    def test_late_freeze_uses_server_time_not_client_claim(self) -> None:
        self._seed_decision_context()
        late_server = FixedClock(datetime(2026, 10, 19, 2, 0, tzinfo=timezone.utc))  # 10:00 +08 > 09:15
        cmd = decisions_commands.FreezeDecisionCommand(
            packet_bytes=self.packet(),
            actor=self.actor,
            client_prepared_at=datetime(2026, 10, 16, 7, 30, tzinfo=timezone.utc),  # client claims on time
        )
        result = decisions_commands.freeze_decision(self.conn, late_server, cmd)
        self.assertEqual("late", result.status)
        self.assertTrue(result.late)
        self.assertEqual("unverified", result.verification_status)


class HealthQueryTests(AppFixture):
    def test_empty_ledger_is_unknown(self) -> None:
        health = health_queries.DataHealthService().evaluate(
            self.conn, as_of=date(2026, 10, 16)
        )
        self.assertEqual("unknown", health.status)

    def test_missing_snapshot_is_blocking(self) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO accounts(account_id, broker, created_at) "
                "VALUES('a1', 'fixture', '2026-01-01T00:00:00+00:00')"
            )
        health = health_queries.DataHealthService().evaluate(
            self.conn, as_of=date(2026, 10, 16), account_id="a1"
        )
        self.assertEqual("red", health.status)
        codes = {issue.code for issue in health.blocking}
        self.assertIn("snapshot_missing", codes)

    def test_verified_fixture_has_no_blocking_issues(self) -> None:
        self.seed_verified_snapshot()
        health = health_queries.DataHealthService().evaluate(
            self.conn, as_of=date(2026, 10, 16), account_id="a1"
        )
        codes = {issue.code for issue in health.blocking}
        self.assertNotIn("snapshot_missing", codes)
        self.assertNotIn("price_missing", codes)
        self.assertNotIn("classification_missing", codes)
        # The fixture freezes no universe for this week, so that stays blocking.
        self.assertIn("universe_missing", codes)
        warning_codes = {issue.code for issue in health.warnings}
        self.assertIn("snapshot_stale", warning_codes)
        self.assertIn("price_stale", warning_codes)
        self.assertIn("decision_missing", warning_codes)
        self.assertIn("red", {health.status, "yellow"})

    def test_unknown_account_is_reported(self) -> None:
        health = health_queries.DataHealthService().evaluate(
            self.conn, as_of=date(2026, 10, 16), account_id="nope"
        )
        self.assertEqual("red", health.status)
        self.assertIn(
            "account_missing", {issue.code for issue in health.blocking}
        )


class DashboardQueryTests(AppFixture):
    def test_dashboard_serializes_with_string_amounts(self) -> None:
        self.seed_verified_snapshot()
        board = dashboard_queries.build(
            self.conn, as_of=date(2026, 10, 16), account_id="a1"
        )
        # Green risk but market/crowding gates have no structured evidence yet:
        # the honest permission is conditional, never "allowed".
        self.assertEqual("conditional", board.permissions["active_attack"])
        payload = to_json(board)
        self.assertEqual("2026-10-16", payload["as_of"])
        self.assertTrue(payload["health"]["status"] in {"red", "yellow", "green", "unknown"})
        self.assertIsInstance(payload["equity"], list)
        risk = payload["risk"]
        if risk is not None and risk["net_asset"] is not None:
            self.assertIsInstance(risk["net_asset"], str)

    def test_positions_carry_price_and_classification_status(self) -> None:
        self.seed_verified_snapshot()
        snapshot_date, rows = portfolio_queries.positions(
            self.conn, "a1", date(2026, 10, 16)
        )
        self.assertEqual("2026-01-02", snapshot_date)
        self.assertEqual(1, len(rows))
        row = rows[0]
        self.assertEqual("000001", row.symbol)
        self.assertEqual("stale", row.price_status)  # price is 2026-01-02
        self.assertEqual("verified", row.classification_status)
        self.assertEqual("50", str(row.quantity))

    def test_risk_view_matches_cli_semantics(self) -> None:
        self.seed_verified_snapshot()
        view = portfolio_queries.risk_view(self.conn, "a1", date(2026, 10, 16))
        self.assertIsNotNone(view)
        self.assertIn(view.status, {"green", "yellow", "red"})
        self.assertTrue(view.state_fidelity_complete)


if __name__ == "__main__":
    unittest.main()
