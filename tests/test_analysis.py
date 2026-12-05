from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from investment_ledger.analysis import (
    SECTOR_STATES,
    SectorMachineInput,
    SectorScores,
    analyze_all_sectors,
    analyze_sector,
    next_sector_state,
    register_sectors,
)
from investment_ledger.app.commands import analysis as analysis_commands
from investment_ledger.app.errors import AppError
from investment_ledger.app.ports import Actor, FixedClock
from investment_ledger.db import connect, initialize


def scores(
    rs: int | None = 2,
    breadth: int | None = 2,
    leadership: int | None = 2,
    flows: int | None = 2,
    fundamentals: int | None = 1,
) -> SectorScores:
    return SectorScores(
        relative_strength=rs, breadth=breadth, leadership=leadership,
        flows=flows, fundamentals=fundamentals,
    )


def machine(
    previous_state: str,
    score: SectorScores,
    streaks: dict[str, int] | None = None,
    **kwargs: object,
):
    return next_sector_state(SectorMachineInput(
        previous_state=previous_state,
        streaks=streaks or {},
        scores=score,
        **kwargs,  # type: ignore[arg-type]
    ))


class SectorStateMachineTests(unittest.TestCase):
    """The eight scenarios from docs/decision-support-design.md §10.2."""

    def test_main_uptrend_confirmation_needs_three_consecutive_closes(self) -> None:
        full = scores()  # total 9, all predicates hold
        day2 = machine("high_divergence", full, {"main": 1, "divergence": 4})
        self.assertEqual("high_divergence", day2.state)
        day3 = machine("high_divergence", full, {"main": 2, "divergence": 5})
        self.assertEqual("main_uptrend", day3.state)
        self.assertEqual(3, day3.consecutive_closes)
        day4 = machine("main_uptrend", full, {"main": 3})
        self.assertEqual("main_uptrend", day4.state)
        self.assertEqual(4, day4.consecutive_closes)

    def test_main_downgrades_to_divergence_on_total_5_to_7(self) -> None:
        weakened = scores(rs=2, breadth=1, leadership=2, flows=1, fundamentals=1)  # 7
        result = machine("main_uptrend", weakened, {"main": 5})
        self.assertEqual("high_divergence", result.state)
        self.assertIn("total_between_5_and_7", result.reasons)

    def test_main_downgrades_even_when_total_still_8_if_breadth_fell(self) -> None:
        intact_total = scores(rs=2, breadth=1, leadership=2, flows=2, fundamentals=1)  # 8
        result = machine(
            "main_uptrend", intact_total, {"main": 5}, breadth_at_last_main=2,
        )
        self.assertEqual("high_divergence", result.state)
        self.assertIn("breadth_downgraded_from_main", result.reasons)

    def test_divergence_to_retreat_needs_two_weak_closes(self) -> None:
        weak = scores(rs=1, breadth=0, leadership=1, flows=1, fundamentals=1)  # 4
        day1 = machine("high_divergence", weak, {"divergence": 3, "low_total": 0})
        self.assertEqual("high_divergence", day1.state)
        day2 = machine("high_divergence", weak, {"divergence": 4, "low_total": 1})
        self.assertEqual("retreat_confirmed", day2.state)
        self.assertEqual(2, day2.consecutive_closes)

    def test_retreat_immediate_on_rs_and_leadership_zero(self) -> None:
        broken = scores(rs=0, breadth=2, leadership=0, flows=1, fundamentals=1)
        result = machine("main_uptrend", broken, {"main": 4})
        self.assertEqual("retreat_confirmed", result.state)
        self.assertEqual(1, result.consecutive_closes)
        logic = machine("main_uptrend", scores(), {"main": 4}, logic_invalidated=True)
        self.assertEqual("retreat_confirmed", logic.state)
        self.assertIn("logic_invalidated", logic.reasons)

    def test_single_day_rebound_after_retreat_never_returns_to_main(self) -> None:
        strong = scores()  # total 9
        result = machine("retreat_confirmed", strong, {})
        self.assertEqual("bottom_watch", result.state)
        self.assertNotEqual("main_uptrend", result.state)

    def test_bottom_to_trial_needs_two_closes_and_three_improved_dims(self) -> None:
        recovering = scores(rs=1, breadth=1, leadership=1, flows=1, fundamentals=1)  # 5? no: 5
        recovering = scores(rs=2, breadth=1, leadership=1, flows=1, fundamentals=1)  # 6
        day1 = machine("bottom_watch", recovering, {}, improved_dims_vs_5d=3)
        self.assertEqual("bottom_watch", day1.state)
        day2 = machine("bottom_watch", recovering, {"reversal_trial": 1}, improved_dims_vs_5d=3)
        self.assertEqual("reversal_trial", day2.state)
        self.assertEqual(2, day2.consecutive_closes)
        no_improvement = machine("bottom_watch", recovering, {"reversal_trial": 1}, improved_dims_vs_5d=2)
        self.assertEqual("bottom_watch", no_improvement.state)

    def test_bottom_to_confirmed_needs_three_closes(self) -> None:
        confirmed_scores = scores(flows=1)  # total 8 with fundamentals 1
        day2 = machine("reversal_trial", confirmed_scores, {"reversal_confirmed": 1})
        self.assertEqual("reversal_trial", day2.state)
        day3 = machine("reversal_trial", confirmed_scores, {"reversal_confirmed": 2})
        self.assertEqual("reversal_confirmed", day3.state)
        self.assertEqual(3, day3.consecutive_closes)

    def test_missing_key_data_blocks_confirmation_but_not_existence(self) -> None:
        no_fundamentals = scores(fundamentals=None)  # total 8, one dim missing
        from_divergence = machine("high_divergence", no_fundamentals, {"main": 2})
        self.assertEqual("high_divergence", from_divergence.state)
        weak = machine("bottom_watch", no_fundamentals, {"reversal_confirmed": 2})
        self.assertEqual("bottom_watch", weak.state)

    def test_missing_data_never_triggers_retreat(self) -> None:
        all_missing = SectorScores(None, None, None, None, None)
        result = machine("main_uptrend", all_missing, {"main": 5})
        self.assertNotEqual("retreat_confirmed", result.state)
        self.assertEqual("high_divergence", result.state)

    def test_weekly_review_promotion_from_reversal_confirmed(self) -> None:
        full = scores()
        realistic = {"main": 3, "reversal_confirmed": 6}
        without_review = machine("reversal_confirmed", full, realistic)
        self.assertEqual("reversal_confirmed", without_review.state)
        promoted = machine(
            "reversal_confirmed", full, dict(realistic), weekly_review=True,
        )
        self.assertEqual("main_uptrend", promoted.state)
        self.assertIn("promoted_at_weekly_review", promoted.reasons)

    def test_reversal_states_fall_back_to_bottom_watch_on_risk(self) -> None:
        result = machine(
            "reversal_confirmed", scores(), {"reversal_confirmed": 5},
            liquidity_squeeze=True,
        )
        self.assertEqual("bottom_watch", result.state)
        self.assertNotEqual("retreat_confirmed", result.state)


class SectorScoringTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.conn = connect(self.root / "ledger.sqlite3")
        initialize(self.conn)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def _seed_prices(self, symbol: str, start: Decimal, drift: Decimal, days: int = 30,
                     *, flat_days: int = 0) -> None:
        price = start
        volume = Decimal("10000")
        rows = []
        for offset in range(days):
            day = f"2026-09-{offset + 1:02d}" if offset + 1 <= 30 else f"2026-10-{offset - 29:02d}"
            rows.append((symbol, day, str(price), str(price), str(price), str(price), str(volume), day + "T07:00:00Z"))
            if offset + 1 >= flat_days:
                price = (price * (Decimal("1") + drift)).quantize(Decimal("0.01"))
            volume = (volume * Decimal("1.02")).quantize(Decimal("1"))
        with self.conn:
            self.conn.execute(
                "INSERT INTO instruments(symbol, exchange, name) VALUES(?, 'SSE', ?) "
                "ON CONFLICT(symbol) DO NOTHING",
                (symbol, symbol),
            )
            self.conn.executemany(
                "INSERT INTO market_prices(symbol, trade_date, open, high, low, close, volume, ingested_at, source, adjustment) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, 'fixture', 'qfq') "
                "ON CONFLICT(symbol, trade_date, adjustment) DO NOTHING",
                rows,
            )

    def _register(self) -> None:
        register_sectors(
            self.conn,
            sectors=[
                {"sector_id": "bench", "name": "宽基基准", "benchmark_id": None},
                {"sector_id": "semi", "name": "半导体", "benchmark_id": "bench"},
            ],
            members=[
                {"sector_id": "bench", "symbol": "600001"},
                {"sector_id": "bench", "symbol": "600002"},
                {"sector_id": "bench", "symbol": "600003"},
                {"sector_id": "semi", "symbol": "688001"},
                {"sector_id": "semi", "symbol": "688002"},
                {"sector_id": "semi", "symbol": "688003"},
            ],
            taxonomy_version="fixture-v1",
            source="fixture",
            valid_from="2026-01-01",
        )

    def _seed_rally(self, *, flat_days: int = 0) -> None:
        self._register()
        for symbol in ("600001", "600002", "600003"):
            self._seed_prices(symbol, Decimal("10"), Decimal("0"))
        for symbol in ("688001", "688002", "688003"):
            self._seed_prices(symbol, Decimal("10"), Decimal("0.01"), flat_days=flat_days)

    def _analyze(self, day: int, hour: int = 16, fundamentals: int = 1):
        as_of = f"2026-09-{day:02d}"
        return analyze_sector(
            self.conn, sector_id="semi", as_of=as_of,
            known_at=f"{as_of}T{hour:02d}:00:00+08:00", fundamentals=fundamentals,
        )

    def test_unavailable_historical_prices_and_volumes_stay_out_of_sector_run(self):
        self._seed_rally()
        with self.conn:
            self.conn.execute(
                "UPDATE market_prices SET ingested_at='2026-09-25T08:00:00.000001Z' WHERE symbol LIKE '688%'"
            )
        early = self._analyze(25)
        self.assertIsNone(early.scores.relative_strength)
        self.assertIsNone(early.scores.flows)
        late = self._analyze(25, 17)
        self.assertIsNotNone(late.scores.relative_strength)
        self.assertIsNotNone(late.scores.flows)
        self.assertEqual(early, self._analyze(25))
        row = self.conn.execute("SELECT known_at FROM analysis_sector_states WHERE sector_id='semi'").fetchone()
        self.assertEqual("2026-09-25T17:00:00+08:00", row[0])

    def test_same_instant_sector_revisions_are_immutable(self):
        self._seed_rally()
        original = self._analyze(25, 16, 1)
        with self.assertRaisesRegex(ValueError, "different inputs"):
            analyze_sector(self.conn, sector_id="semi", as_of="2026-09-25",
                           known_at="2026-09-25T08:00:00Z", fundamentals=2)
        self.assertEqual(original, self._analyze(25))

    def test_backfilled_earlier_version_does_not_displace_latest_close(self):
        self._seed_rally()
        latest = self._analyze(25, 18, 2)
        old = self._analyze(25, 16, 1)
        self.assertNotEqual(old.run_id, latest.run_id)
        row = self.conn.execute("SELECT known_at FROM analysis_sector_states WHERE sector_id='semi'").fetchone()
        self.assertEqual("2026-09-25T18:00:00+08:00", row[0])
        old_rows = self.conn.execute("SELECT known_at FROM analysis_sector_state_history WHERE sector_id='semi'").fetchall()
        self.assertEqual(["2026-09-25T16:00:00+08:00"], [item[0] for item in old_rows])
        self.assertEqual(old, self._analyze(25, 16, 1))

    def test_undated_legacy_prices_do_not_supply_sector_evidence(self):
        self._seed_rally()
        with self.conn:
            self.conn.execute("UPDATE market_prices SET ingested_at=NULL")
        result = self._analyze(25)
        self.assertIsNone(result.scores.relative_strength)
        self.assertIsNone(result.scores.flows)

    def test_three_runs_of_one_close_count_once(self) -> None:
        self._seed_rally()
        first = self._analyze(25)
        self._analyze(25, 17)
        self.assertEqual(first, self._analyze(25, 18))
        self.assertEqual("bottom_watch", self._analyze(26).state)
        third = self._analyze(27)
        self.assertEqual(("reversal_confirmed", 3), (third.state, third.consecutive_closes))

    def test_later_retry_preserves_original_state_run_and_snapshot(self) -> None:
        self._seed_rally()
        self._analyze(25)
        self._analyze(26)
        tables = ("analysis_sector_states", "analysis_inference_runs", "decision_snapshots")
        before = {table: self.conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
                  for table in tables}
        self._analyze(25, 18)
        for table in tables:
            with self.subTest(table=table):
                self.assertEqual(before[table], self.conn.execute(
                    f"SELECT * FROM {table} ORDER BY rowid"
                ).fetchall())

    def test_revised_same_day_scores_replace_one_close(self) -> None:
        self._seed_rally()
        original = self._analyze(25)
        revised = self._analyze(25, 17, fundamentals=2)
        self.assertNotEqual(original.run_id, revised.run_id)
        self.assertEqual("bottom_watch", self._analyze(26).state)
        self.assertEqual("reversal_confirmed", self._analyze(27).state)

    def test_trial_compares_with_fifth_strictly_earlier_close(self) -> None:
        self._seed_rally(flat_days=24)
        for day in range(23, 29):
            result = self._analyze(day, fundamentals=0)
            self.assertEqual("bottom_watch", result.state)
        self.assertEqual("reversal_trial", self._analyze(29, fundamentals=0).state)

    def test_recomputed_close_records_new_inference_after_history_backfill(self) -> None:
        self._seed_rally()
        self._analyze(26)
        original = self._analyze(27)
        self._analyze(25)
        self._analyze(26, 17)
        revised = self._analyze(27, 17)
        self.assertEqual("reversal_confirmed", revised.state)
        for outcome, expected in ((original, "bottom_watch"), (revised, "reversal_confirmed")):
            row = self.conn.execute(
                "SELECT outputs_json FROM analysis_inference_runs WHERE run_id = ?", (outcome.run_id,)
            ).fetchone()
            self.assertEqual(expected, json.loads(row["outputs_json"])["state"])

    def test_rising_sector_scores_positive_dimensions(self) -> None:
        for symbol in ("600001", "600002", "600003"):
            self._seed_prices(symbol, Decimal("10"), Decimal("0"))
        for symbol in ("688001", "688002", "688003"):
            self._seed_prices(symbol, Decimal("10"), Decimal("0.01"))
        self._register()
        outcomes = analyze_all_sectors(
            self.conn,
            as_of="2026-09-30",
            known_at="2026-09-30T16:00:00+08:00",
            fundamentals={"semi": 1},
        )
        self.assertIn("semi", outcomes)
        self.assertIn(outcomes["semi"].state, SECTOR_STATES)
        stored = self.conn.execute(
            "SELECT scores_json FROM analysis_sector_states WHERE sector_id = 'semi'"
        ).fetchone()
        result = json.loads(stored["scores_json"])
        # A constant-drift rally has positive but flat-to-declining relative
        # momentum, so 2 requires "at least one leg still improving".
        self.assertIn(result["relative_strength"], (1, 2))
        self.assertEqual(2, result["breadth"])
        self.assertEqual(2, result["leadership"])
        self.assertIn(result["flows"], (0, 1, 2))
        self.assertEqual(1, result["fundamentals"])

    def test_fundamentals_missing_records_missing_and_blocks_main(self) -> None:
        for symbol in ("600001", "600002", "600003"):
            self._seed_prices(symbol, Decimal("10"), Decimal("0"))
        for symbol in ("688001", "688002", "688003"):
            self._seed_prices(symbol, Decimal("10"), Decimal("0.01"))
        self._register()
        outcomes = analyze_all_sectors(
            self.conn, as_of="2026-09-30", known_at="2026-09-30T16:00:00+08:00",
        )
        self.assertIn("fundamentals_manual_input_missing", outcomes["semi"].missing)
        self.assertNotEqual("reversal_confirmed", outcomes["semi"].state)

    def test_evidence_snapshot_written_with_sector_scope(self) -> None:
        for symbol in ("600001", "600002", "600003"):
            self._seed_prices(symbol, Decimal("10"), Decimal("0"))
        self._seed_prices("688001", Decimal("10"), Decimal("0.01"))
        self._seed_prices("688002", Decimal("10"), Decimal("0.01"))
        self._seed_prices("688003", Decimal("10"), Decimal("0.01"))
        self._register()
        analyze_all_sectors(
            self.conn, as_of="2026-09-30", known_at="2026-09-30T16:00:00+08:00",
            fundamentals={"semi": 1},
        )
        row = self.conn.execute(
            "SELECT as_of_date, scope_type, scope_id, signal_type, payload_json, "
            "verification_status FROM decision_snapshots WHERE scope_type = 'sector'"
        ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual("semi", row["scope_id"])
        self.assertEqual("sector_state", row["signal_type"])
        payload = json.loads(row["payload_json"])
        self.assertIn(payload["status"], SECTOR_STATES)
        self.assertIn("total", payload["metrics"])

    def test_benchmark_change_is_rejected(self) -> None:
        for symbol in ("600001", "600002", "600003"):
            self._seed_prices(symbol, Decimal("10"), Decimal("0"))
        for symbol in ("688001", "688002", "688003"):
            self._seed_prices(symbol, Decimal("10"), Decimal("0.01"))
        self._register()
        analyze_all_sectors(
            self.conn, as_of="2026-09-30", known_at="2026-09-30T16:00:00+08:00",
            fundamentals={"semi": 1},
        )
        register_sectors(
            self.conn,
            sectors=[
                {"sector_id": "bench2", "name": "新基准", "benchmark_id": None},
                {"sector_id": "semi", "name": "半导体", "benchmark_id": "bench2"},
            ],
            members=[{"sector_id": "bench2", "symbol": "600001"}],
            taxonomy_version="fixture-v1",
            source="fixture-2",
            valid_from="2026-01-01",
        )
        for day in ("2026-09-30", "2026-10-01"):
            with self.subTest(day=day), self.assertRaisesRegex(ValueError, "benchmark changed"):
                analyze_all_sectors(
                    self.conn, as_of=day, known_at=f"{day}T16:00:00+08:00",
                    fundamentals={"semi": 1},
                )

    def test_inference_run_recorded_with_inputs_hash(self) -> None:
        for symbol in ("600001", "600002", "600003"):
            self._seed_prices(symbol, Decimal("10"), Decimal("0"))
        for symbol in ("688001", "688002", "688003"):
            self._seed_prices(symbol, Decimal("10"), Decimal("0.01"))
        self._register()
        analyze_all_sectors(
            self.conn, as_of="2026-09-30", known_at="2026-09-30T16:00:00+08:00",
            fundamentals={"semi": 1},
        )
        row = self.conn.execute(
            "SELECT kind, as_of, model_version, inputs_json, outputs_json "
            "FROM analysis_inference_runs WHERE kind = 'sector_state'"
        ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual("2026-09-30", row["as_of"])
        self.assertIn("state", json.loads(row["outputs_json"]))


class AnalysisCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.conn = connect(self.root / "ledger.sqlite3")
        initialize(self.conn)
        self.clock = FixedClock(datetime(2026, 10, 18, 8, 0, tzinfo=timezone.utc))
        self.actor = Actor("tester")

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def test_sector_import_rolls_back_when_audit_insert_fails(self) -> None:
        self.conn.execute(
            "CREATE TEMP TRIGGER fail_sector_audit BEFORE INSERT ON audit_log "
            "WHEN NEW.action = 'analysis.sectors.import' "
            "BEGIN SELECT RAISE(ABORT, 'fixture audit failure'); END"
        )
        cmd = analysis_commands.ImportSectorsCommand(
            sectors_data=b"sector_id,name\nfixture,Fixture\n",
            members_data=b"sector_id,symbol\nfixture,600001\n",
            taxonomy_version="v1", source="fixture", valid_from="2026-01-01", actor=self.actor,
        )
        with self.assertRaisesRegex(AppError, "fixture audit failure"):
            analysis_commands.import_sectors(self.conn, self.clock, cmd)
        for table in ("analysis_sectors", "analysis_sector_members", "instruments", "audit_log"):
            with self.subTest(table=table):
                self.assertEqual(0, self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])

    def test_import_analyze_and_call_registry_with_audit(self) -> None:
        sectors_csv = (
            "sector_id,name,benchmark_id\nbench,宽基基准,\nsemi,半导体,bench\n"
        ).encode("utf-8")
        members_csv = (
            "sector_id,symbol,name\nbench,600001,A\nbench,600002,B\nbench,600003,C\n"
            "semi,688001,X\nsemi,688002,Y\nsemi,688003,Z\n"
        ).encode("utf-8")
        sector_count, member_count = analysis_commands.import_sectors(
            self.conn, self.clock, analysis_commands.ImportSectorsCommand(
                sectors_data=sectors_csv, members_data=members_csv,
                taxonomy_version="v1", source="fixture", valid_from="2026-01-01",
                actor=self.actor,
            )
        )
        self.assertEqual((2, 6), (sector_count, member_count))
        for symbol, drift in (
            ("600001", "0"), ("600002", "0"), ("600003", "0"),
            ("688001", "0.01"), ("688002", "0.01"), ("688003", "0.01"),
        ):
            price = Decimal("10")
            volume = Decimal("10000")
            rows = []
            for offset in range(30):
                day = f"2026-09-{offset + 1:02d}"
                rows.append((symbol, day, str(price), str(price), str(price), str(price), str(volume)))
                price = (price * (Decimal("1") + Decimal(drift))).quantize(Decimal("0.01"))
                volume = (volume * Decimal("1.02")).quantize(Decimal("1"))
            with self.conn:
                self.conn.execute(
                    "INSERT INTO instruments(symbol, exchange, name) VALUES(?, 'SSE', ?) "
                    "ON CONFLICT(symbol) DO NOTHING", (symbol, symbol)
                )
                self.conn.executemany(
                    "INSERT INTO market_prices(symbol, trade_date, open, high, low, close, volume, source, adjustment) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?, 'fixture', 'qfq') "
                    "ON CONFLICT(symbol, trade_date, adjustment) DO NOTHING", rows,
                )
        outcomes = analysis_commands.analyze_sectors(
            self.conn, self.clock, analysis_commands.AnalyzeSectorsCommand(
                as_of="2026-09-30", fundamentals={"semi": 1}, manual={},
                weekly_review=False, actor=self.actor,
            )
        )
        self.assertIn("semi", outcomes)
        call_id = analysis_commands.record_call(
            self.conn, self.clock, analysis_commands.RecordCallCommand(
                subject_type="sector", subject_id="semi",
                claim="半导体板块在未来 3 个月维持主升",
                direction="up", horizon="3m", confidence="medium",
                invalidation="相对强弱 20 日转负且龙头批量破位",
                actor=self.actor, review_at="2027-01-18",
                decision_impact="维持板块持仓上限；主升失格即复核",
            )
        )
        analysis_commands.review_call(
            self.conn, self.clock, analysis_commands.ReviewCallCommand(
                call_id=call_id, status="review", outcome={"evidence": "recheck"},
                notes="季度复核", actor=self.actor,
            )
        )
        status = self.conn.execute(
            "SELECT status FROM analysis_calls WHERE call_id = ?", (call_id,)
        ).fetchone()["status"]
        self.assertEqual("review", status)
        actions = {
            row["action"] for row in self.conn.execute(
                "SELECT action FROM audit_log ORDER BY seq"
            )
        }
        self.assertTrue({"analysis.sectors.import", "analysis.sectors.run",
                         "analysis.call.record", "analysis.call.review"} <= actions)


if __name__ == "__main__":
    unittest.main()
