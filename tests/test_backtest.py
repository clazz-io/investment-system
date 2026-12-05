from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from investment_ledger.backtest import (
    BacktestBar,
    BacktestRequest,
    ClassificationObservation,
    MacroObservation,
    ValuationObservation,
    audit_inputs,
    audit_input_files,
    audit_ledger_database,
    run_backtest,
    synthetic_request,
    write_backtest_reports,
)
from investment_ledger.risk import Rules


def _bars() -> tuple[BacktestBar, ...]:
    rows: list[BacktestBar] = []
    prices = {
        "000001": [10, 10.5, 11, 11.5, 12, 12.5],
        "600001": [20, 19.8, 20.2, 20.0, 20.4, 20.1],
    }
    dates = [
        "2026-01-02",
        "2026-01-05",
        "2026-01-06",
        "2026-01-07",
        "2026-01-08",
        "2026-01-09",
    ]
    for symbol, values in prices.items():
        previous = None
        for day, close in zip(dates, values):
            price = Decimal(str(close))
            rows.append(
                BacktestBar(
                    symbol=symbol,
                    trade_date=day,
                    open=price,
                    high=price,
                    low=price,
                    close=price,
                    previous_close=previous,
                    volume=Decimal("100000"),
                    known_at=day,
                )
            )
            previous = price
    return tuple(rows)


def _classifications() -> tuple[ClassificationObservation, ...]:
    return tuple(
        ClassificationObservation(
            symbol=symbol,
            valid_from="2026-01-01",
            valid_to=None,
            stock_type="growth" if symbol == "000001" else "value",
            industry="industry-a" if symbol == "000001" else "industry-b",
            industry_chain="chain-a" if symbol == "000001" else "chain-b",
            profit_driver="driver-a" if symbol == "000001" else "driver-b",
            known_at="2026-01-01",
            verified=True,
            source="fixture",
        )
        for symbol in ("000001", "600001")
    )


def _valuations() -> tuple[ValuationObservation, ...]:
    return tuple(
        ValuationObservation(
            symbol=symbol,
            as_of="2026-01-01",
            known_at="2026-01-01",
            pe=Decimal("20") if symbol == "000001" else Decimal("12"),
            forward_growth=Decimal("0.30") if symbol == "000001" else Decimal("0.08"),
            dividend_yield=None,
            source="fixture",
        )
        for symbol in ("000001", "600001")
    )


class BacktestTests(unittest.TestCase):
    def test_price_availability_at_shanghai_close_on_every_session(self) -> None:
        base = synthetic_request()
        for day in ("2026-01-02", "2026-01-05", "2026-01-09"):
            for known_at, accepted in (
                (day, True),
                (day + "T15:00:00+08:00", True),
                (day + "T07:00:00Z", True),
                (day + "T16:00:00+09:00", True),
                (day + "T15:00:00.000001+08:00", False),
                (day + "T07:00:01Z", False),
                (day + "T14:00:00+06:00", False),
                (day + "T12:00:00", False),
                ("2026-01-10", False),
                (day + " invalid", False),
                (None, False),
            ):
                with self.subTest(day=day, known_at=known_at):
                    bars = tuple(replace(b, known_at=known_at)
                                 if (b.symbol, b.trade_date) == ("000001", day) else b
                                 for b in base.bars)
                    result = run_backtest(replace(base, bars=bars))
                    self.assertEqual(accepted, result.readiness.ready)
                    if not accepted:
                        self.assertEqual("blocked", result.status)
                        self.assertIn("DATA_NO_POINT_IN_TIME", {i.code for i in result.issues})
                        self.assertFalse(result.strategies)

    def test_first_signal_requires_each_dataset_by_the_shanghai_close(self) -> None:
        base = replace(synthetic_request(), strategies=("FULL",))
        for dataset, missing_code in (
            ("classifications", "DATA_NO_CLASSIFICATION_HISTORY"),
            ("valuations", "DATA_NO_VALUATION_HISTORY"),
            ("macro", "DATA_NO_MACRO_HISTORY"),
        ):
            for known_at, available in (
                ("2026-01-02", True),
                ("2026-01-02T16:00:00+09:00", True),
                ("2026-01-02T07:00:01Z", False),
                ("2026-01-02T07:00:00", False),
            ):
                with self.subTest(dataset=dataset, known_at=known_at):
                    rows = tuple(replace(row, known_at=known_at) for row in getattr(base, dataset))
                    result = run_backtest(replace(base, **{dataset: rows}))
                    self.assertEqual(available, result.readiness.ready)
                    if available:
                        self.assertTrue(result.strategies["FULL"].trades)
                    else:
                        self.assertIn(missing_code, {issue.code for issue in result.issues})

    def test_after_close_revisions_first_affect_the_following_signal(self) -> None:
        base = replace(synthetic_request(), strategies=("FULL",), rebalance_every=1)
        late = "2026-01-02T07:00:01Z"
        for dataset, revision in (
            ("valuations", replace(base.valuations[0], as_of="2026-01-02", known_at=late, pe=Decimal("99"))),
            ("macro", MacroObservation("2026-01-02", late, "risk_off", "synthetic")),
        ):
            with self.subTest(dataset=dataset):
                request = replace(base, **{dataset: (*getattr(base, dataset), revision)})
                arm = run_backtest(request).strategies["FULL"]
                self.assertEqual(
                    [("2026-01-05", "buy"), ("2026-01-06", "sell")],
                    [(t.execution_date, t.action) for t in arm.trades if t.filled_quantity > 0],
                )

    def test_open_capacity_uses_classifications_from_the_signal_close(self) -> None:
        base = synthetic_request()
        shared = tuple(replace(c, industry="shared") for c in base.classifications)
        for known_at, expected_fill in (
            ("2026-01-02T07:00:00Z", 8000),
            ("2026-01-02T07:00:01Z", 4000),
            ("2026-01-05T13:00:00+08:00", 4000),
        ):
            with self.subTest(known_at=known_at):
                revision = replace(shared[1], industry="separate", valid_from="2026-01-02",
                                   known_at=known_at)
                request = replace(base, strategies=("B1",), classifications=(*shared, revision),
                                  rules=replace(base.rules, industry_active_limit=Decimal("0.12")))
                trades = run_backtest(request).strategies["B1"].trades
                buy = next(t for t in trades if (t.symbol, t.fill_date) == ("600001", "2026-01-05"))
                self.assertEqual(expected_fill, buy.filled_quantity)

    def test_open_capacity_is_independent_of_the_execution_close(self) -> None:
        base = synthetic_request()
        request = replace(base, strategies=("B1",),
                          rules=replace(base.rules, industry_active_limit=Decimal("0.12")),
                          classifications=tuple(replace(c, industry="shared") for c in base.classifications))
        for close in ("10.5", "11.43"):
            with self.subTest(close=close):
                bars = tuple(replace(b, close=Decimal(close), high=Decimal(close))
                             if (b.symbol, b.trade_date) == ("000001", "2026-01-05") else b
                             for b in request.bars)
                result = run_backtest(replace(request, bars=bars)).strategies["B1"]
                fills = {t.symbol: t.filled_quantity for t in result.trades if t.fill_date == "2026-01-05"}
                # 12% of 2M less 15,200 shares at the 10.50 open leaves 80,400.
                self.assertEqual({"000001": 15200, "600001": 4000}, fills)

    def test_passive_drift_reports_each_daily_absolute_breach(self) -> None:
        base = synthetic_request()
        days = sorted({b.trade_date for b in base.bars})
        prices = list(map(Decimal, ("10", "10", "11.90", "13.90", "15.97", "15.97")))
        symbols = ("300001", "300002", "300003", "300004")
        bars = tuple(
            BacktestBar(symbol, day, price, price, price, price, prices[max(i - 1, 0)],
                        Decimal("100000"), day)
            for symbol in symbols for i, (day, price) in enumerate(zip(days, prices))
        )
        request = replace(
            base, strategies=("B1",), rebalance_every=10, bars=bars,
            costs=replace(base.costs, minimum_commission=Decimal(0), commission_rate=Decimal(0),
                          slippage_bps=Decimal(0)),
            classifications=tuple(replace(base.classifications[0], symbol=s, industry=s,
                                          industry_chain=s, profit_driver="shared") for s in symbols),
        )
        result = run_backtest(request)
        arm = result.strategies["B1"]
        self.assertEqual({"2026-01-05"}, {t.fill_date for t in arm.trades})
        self.assertEqual(Decimal("0.4063"), (arm.daily[-1].positions_value / arm.daily[-1].nav)
                         .quantize(Decimal("0.0001")))
        self.assertEqual(3, arm.metrics["rule_violations"])
        breaches = [i.evidence for i in arm.issues if i.code == "RULE_VIOLATION"]
        self.assertEqual(days[3:], [e["trade_date"] for e in breaches])
        for day, breach in zip(arm.daily[3:], breaches):
            self.assertEqual("profit_driver_absolute_limit", breach["rule"])
            self.assertEqual("shared", breach["group"])
            self.assertEqual(Decimal("0.35"), Decimal(breach["limit"]))
            self.assertEqual(day.positions_value / day.nav, Decimal(breach["actual"]))
        with tempfile.TemporaryDirectory() as tmp:
            json_path, md_path = write_backtest_reports(result, tmp)
            report = json.loads(json_path.read_text())["strategies"]["B1"]
            self.assertEqual("3", report["metrics"]["rule_violations"])
            self.assertIn("profit_driver_absolute_limit", md_path.read_text())

    def test_close_account_hard_limits_count_actual_breaches(self) -> None:
        base = synthetic_request()
        # The first buy fits exactly at both limits. Appreciation on Jan 6
        # crosses both, with no further orders.
        price = Decimal("10")
        bars = tuple(replace(b, open=price, low=price, high=price, close=price)
                     if b.trade_date != "2026-01-06" else b
                     for b in base.bars if b.symbol == "000001" and b.trade_date <= "2026-01-06")
        request = replace(base, bars=bars, strategies=("B1",), rebalance_every=10,
                          costs=replace(base.costs, commission_rate=Decimal(0),
                                        minimum_commission=Decimal(0), slippage_bps=Decimal(0)),
                          rules=replace(base.rules, cash_red_min=Decimal(".92"), cash_target_min=Decimal(".92"),
                                        stock_to_nav_red_max=Decimal(".08")))
        arm = run_backtest(request).strategies["B1"]
        self.assertEqual(2, arm.metrics["rule_violations"])
        self.assertEqual(
            {("2026-01-06", "cash_red_min"), ("2026-01-06", "stock_to_nav_red_max")},
            {(i.evidence["trade_date"], i.evidence["rule"]) for i in arm.issues},
        )

    def test_missing_held_bar_blocks_only_affected_arms(self) -> None:
        base = synthetic_request()
        for day in ("2026-01-06", "2026-01-07"):
            with self.subTest(day=day):
                bars = tuple(b for b in base.bars if (b.symbol, b.trade_date) != ("000001", day))
                result = run_backtest(replace(base, bars=bars))
                self.assertEqual("blocked", result.status)
                arm = result.strategies["FULL"]
                self.assertEqual("blocked", arm.status)
                self.assertFalse(arm.metrics)
                self.assertTrue(all(d.trade_date < day for d in arm.daily))
                issue = next(i for i in arm.issues if i.severity == "blocker")
                self.assertEqual(day, issue.evidence["trade_date"])
                self.assertIn("000001", issue.evidence["symbols"])
                self.assertIn(issue, result.issues)
                self.assertEqual("success", result.strategies["B0"].status)

    def test_missing_unheld_bar_preserves_full_result(self) -> None:
        base = replace(synthetic_request(), strategies=("FULL",))
        bars = tuple(b for b in base.bars if (b.symbol, b.trade_date) != ("600001", "2026-01-06"))
        self.assertEqual(run_backtest(base).strategies, run_backtest(replace(base, bars=bars)).strategies)

    def test_missing_point_in_time_inputs_block_full_framework(self) -> None:
        request = BacktestRequest(
            bars=_bars(),
            classifications=(),
            valuations=(),
            macro=(),
            strategies=("FULL",),
            survivorship_checked=False,
        )

        readiness = audit_inputs(request)
        codes = {issue.code for issue in readiness.issues}
        self.assertFalse(readiness.ready)
        self.assertIn("DATA_NO_CLASSIFICATION_HISTORY", codes)
        self.assertIn("DATA_NO_VALUATION_HISTORY", codes)
        self.assertIn("DATA_NO_MACRO_HISTORY", codes)
        self.assertIn("DATA_SURVIVORSHIP_BIAS", codes)
        self.assertIn("DATA_NO_POINT_IN_TIME", codes)

    def test_rule_conflict_is_recorded_without_mutating_rules(self) -> None:
        rules = Rules.default()
        conflicting = Rules(
            **{
                **rules.__dict__,
                "profit_driver_active_limit": Decimal("0.36"),
            }
        )
        request = BacktestRequest(
            bars=_bars(),
            classifications=_classifications(),
            valuations=_valuations(),
            macro=(MacroObservation("2026-01-01", "2026-01-01", "neutral", "fixture"),),
            rules=conflicting,
            strategies=("FULL",),
            survivorship_checked=True,
        )
        codes = {issue.code for issue in audit_inputs(request).issues}
        self.assertIn("RULE_CONFIG_CONFLICT", codes)
        self.assertEqual(Decimal("0.36"), conflicting.profit_driver_active_limit)

    def test_synthetic_run_is_deterministic_and_uses_next_session_open(self) -> None:
        first = run_backtest(synthetic_request())
        second = run_backtest(synthetic_request())

        self.assertEqual("success", first.status)
        self.assertEqual(first.run_id, second.run_id)
        self.assertEqual(first.manifest_sha256, second.manifest_sha256)
        self.assertEqual(set(first.strategies), {"B0", "B1", "B2", "B3", "B4", "FULL"})
        self.assertEqual(
            [day.trade_date for day in first.strategies["FULL"].daily],
            sorted(day.trade_date for day in first.strategies["FULL"].daily),
        )
        trades = first.strategies["FULL"].trades
        self.assertTrue(trades)
        self.assertTrue(all(trade.signal_date < trade.execution_date for trade in trades))
        self.assertEqual("2026-01-05", trades[0].execution_date)
        self.assertEqual("2026-01-05", trades[0].fill_date)
        self.assertEqual(Decimal("0"), first.strategies["FULL"].metrics["rule_violations"])
        self.assertNotIn("winning_trade_count", first.strategies["FULL"].metrics)
        self.assertIn("exit_trade_count", first.strategies["FULL"].metrics)

    def test_execution_handles_t1_limit_lock_and_costs(self) -> None:
        bars = list(_bars())
        bars[2] = BacktestBar(
            symbol="000001",
            trade_date="2026-01-06",
            open=Decimal("11"),
            high=Decimal("11"),
            low=Decimal("11"),
            close=Decimal("11"),
            previous_close=Decimal("10.5"),
            volume=Decimal("100000"),
            known_at="2026-01-06",
        )
        bars[3] = BacktestBar(
            symbol="000001",
            trade_date="2026-01-07",
            open=Decimal("12.5"),
            high=Decimal("12.5"),
            low=Decimal("12.5"),
            close=Decimal("12.5"),
            previous_close=Decimal("11"),
            volume=Decimal("100000"),
            known_at="2026-01-07",
        )
        request = BacktestRequest(
            bars=tuple(bars),
            classifications=_classifications(),
            valuations=_valuations(),
            macro=(MacroObservation("2026-01-01", "2026-01-01", "neutral", "fixture"),),
            strategies=("B2",),
            survivorship_checked=True,
        )
        result = run_backtest(request)
        strategy = result.strategies["B2"]
        self.assertGreater(strategy.metrics["costs"], Decimal("0"))
        reasons = {reason for trade in strategy.trades for reason in trade.reason_codes}
        self.assertIn("limit_up_locked", reasons)

    def test_reports_are_json_and_markdown_and_private_audit_is_aggregate(self) -> None:
        result = run_backtest(synthetic_request())
        with tempfile.TemporaryDirectory() as tmp:
            paths = write_backtest_reports(result, Path(tmp))
            self.assertEqual({"backtest.json", "backtest.md"}, {path.name for path in paths})
            payload = json.loads((Path(tmp) / "backtest.json").read_text(encoding="utf-8"))
            self.assertEqual(result.run_id, payload["run_id"])

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "legacy.sqlite3"
            import sqlite3

            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE trades(account_id TEXT, trade_date TEXT)")
            conn.execute("CREATE TABLE market_prices(symbol TEXT, trade_date TEXT)")
            conn.execute("CREATE TABLE account_snapshots(verification_status TEXT, cash TEXT, debt TEXT, net_asset TEXT)")
            conn.commit()
            conn.close()
            audit = audit_ledger_database(db)
            self.assertIn("DATA_NO_MACRO_HISTORY", {issue.code for issue in audit.issues})
            self.assertIn("DATA_NO_VERIFIED_OPENING_STATE", {issue.code for issue in audit.issues})
            self.assertNotIn("account_id", json.dumps(audit.to_dict(), ensure_ascii=False))

    def test_empty_macro_table_is_not_treated_as_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "empty-macro.sqlite3"
            import sqlite3

            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE analysis_observations(id TEXT)")
            conn.commit()
            conn.close()
            audit = audit_ledger_database(db)
            self.assertIn("DATA_NO_MACRO_HISTORY", {issue.code for issue in audit.issues})

    def test_input_file_audit_uses_a_sandbox_and_preserves_unverified_opening(self) -> None:
        from investment_ledger.db import SCHEMA_VERSION, connect, initialize

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "ledger.sqlite3"
            conn = connect(db)
            initialize(conn)
            conn.close()
            holdings = root / "holdings.csv"
            holdings.write_text(
                "证券名称,证券代码,可用数量,当前数量,成本价,市值价,市值,融资负债数量,融资负债金额,市场\n"
                "测试股份,601567,100,100,10,11,1100,0,0,上海\n",
                encoding="utf-8-sig",
            )

            report = audit_input_files(db, holdings, "2026-08-23", ())
            self.assertEqual(1, report["holdings"]["positions"])
            self.assertEqual(SCHEMA_VERSION, report["source_schema_version"])
            self.assertEqual(SCHEMA_VERSION, report["sandbox_schema_version"])
            self.assertEqual("unverified", report["holdings"]["verification_status"])
            self.assertIn("missing_account_summary", report["holdings"]["reason_codes"])
            self.assertIn("DATA_NO_VERIFIED_OPENING_STATE", {item["code"] for item in report["issues"]})
            self.assertNotIn(str(root), json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
