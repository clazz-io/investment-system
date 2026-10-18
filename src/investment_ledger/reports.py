from __future__ import annotations

import csv
import json
import os
import sqlite3
import tempfile
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from .replay import SCENARIOS


OUTPUT_FILES = (
    "run-summary.json",
    "scenario-summary.csv",
    "daily-equity.csv",
    "replay-events.csv",
    "risk-snapshots.csv",
    "report.md",
)


def _atomic_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False
    ) as handle:
        handle.write(content)
        temp_name = handle.name
    os.replace(temp_name, path)


def _atomic_csv(path: Path, fieldnames: list[str], rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8-sig", newline="", dir=path.parent, delete=False
    ) as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
        temp_name = handle.name
    os.replace(temp_name, path)


def _initial_nav(
    conn: sqlite3.Connection,
    date_from: str,
    initial: dict[str, object],
) -> tuple[Decimal, bool, list[str]]:
    cash = Decimal(str(initial["cash"]))
    debt = Decimal(str(initial.get("debt", "0")))
    market_value = Decimal("0")
    missing: list[str] = []
    for symbol, raw_position in dict(initial.get("positions", {})).items():
        position = dict(raw_position)
        row = conn.execute(
            "SELECT close FROM market_prices WHERE symbol = ? AND trade_date <= ? "
            "ORDER BY trade_date DESC, CASE WHEN adjustment = 'qfq' THEN 0 ELSE 1 END LIMIT 1",
            (symbol, date_from),
        ).fetchone()
        if row is None:
            missing.append(symbol)
        else:
            market_value += Decimal(str(position["quantity"])) * Decimal(row["close"])
    return cash + market_value - debt, not missing, sorted(missing)


def _scenario_rows(
    conn: sqlite3.Connection,
    run_id: str,
    initial_nav: Decimal,
    initial_complete: bool,
    replay_complete: bool,
) -> list[dict[str, object]]:
    output: list[dict[str, object]] = []
    for scenario in SCENARIOS:
        daily = conn.execute(
            "SELECT * FROM daily_portfolios WHERE run_id = ? AND scenario = ? ORDER BY trade_date",
            (run_id, scenario),
        ).fetchall()
        events = conn.execute(
            "SELECT decision, COUNT(*) AS n FROM replay_events "
            "WHERE run_id = ? AND scenario = ? GROUP BY decision",
            (run_id, scenario),
        ).fetchall()
        counts = {row["decision"]: row["n"] for row in events}
        ending = daily[-1] if daily else None
        ending_complete = bool(ending and ending["complete"])
        ending_nav = None if ending is None else Decimal(ending["net_asset"])
        performance_valid = bool(
            initial_complete
            and replay_complete
            and daily
            and all(bool(row["complete"]) for row in daily)
        )
        total_return = None
        if (
            performance_valid
            and ending_complete
            and initial_nav != 0
            and ending_nav is not None
        ):
            total_return = ending_nav / initial_nav - Decimal("1")
        drawdowns = [
            Decimal(row["drawdown"])
            for row in daily
            if row["drawdown"] is not None
        ]
        output.append(
            {
                "scenario": scenario,
                "initial_nav": str(initial_nav) if initial_complete else "",
                "ending_nav": "" if ending_nav is None else str(ending_nav),
                "performance_valid": performance_valid,
                "total_return": "" if total_return is None else str(total_return),
                "max_drawdown": (
                    "" if not performance_valid or not drawdowns else str(min(drawdowns))
                ),
                "events": sum(counts.values()),
                "executed": counts.get("executed", 0),
                "partial": counts.get("partial", 0),
                "blocked": counts.get("blocked", 0),
                "complete_days": sum(int(row["complete"]) for row in daily),
                "incomplete_days": sum(not bool(row["complete"]) for row in daily),
            }
        )
    return output


def write_run_reports(
    conn: sqlite3.Connection,
    run_id: str,
    out_dir: Path | str,
) -> tuple[Path, ...]:
    out = Path(out_dir).expanduser().resolve()
    run = conn.execute(
        "SELECT r.*, v.rules_json FROM replay_runs r JOIN rule_versions v USING(rule_id) "
        "WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    if run is None:
        raise ValueError(f"unknown run_id: {run_id}")
    initial = json.loads(run["initial_state_json"])
    initial_nav, initial_valuation_complete, initial_missing = _initial_nav(
        conn, run["date_from"], initial
    )
    initial_state_verified = initial.get("state_verified") is True
    initial_complete = initial_state_verified and initial_valuation_complete
    replay_complete = run["status"] == "success"
    scenario_rows = _scenario_rows(
        conn, run_id, initial_nav, initial_complete, replay_complete
    )
    daily_rows = [
        dict(row)
        for row in conn.execute(
            "SELECT scenario, trade_date, cash, debt, market_value, net_asset, drawdown, "
            "complete, missing_data_json FROM daily_portfolios WHERE run_id = ? "
            "ORDER BY scenario, trade_date",
            (run_id,),
        )
    ]
    event_rows = [
        dict(row)
        for row in conn.execute(
            "SELECT e.scenario, e.sequence_no, e.trade_id, t.trade_date, t.symbol, "
            "t.business_type, t.quantity AS requested_quantity, e.decision, "
            "e.executed_quantity, e.reason_code, e.detail "
            "FROM replay_events e JOIN trades t USING(trade_id) WHERE e.run_id = ? "
            "ORDER BY e.scenario, e.sequence_no",
            (run_id,),
        )
    ]
    rules = json.loads(run["rules_json"])
    cash_red = Decimal(rules["cash_red_min"])
    stock_red = Decimal(rules["stock_to_nav_red_max"])
    risk_rows: list[dict[str, object]] = []
    for row in daily_rows:
        nav = Decimal(row["net_asset"])
        cash = Decimal(row["cash"])
        market_value = Decimal(row["market_value"])
        complete = bool(row["complete"])
        cash_ratio = None if nav <= 0 or not complete else cash / nav
        stock_ratio = None if nav <= 0 or not complete else market_value / nav
        account_red = (
            "unverified"
            if cash_ratio is None or stock_ratio is None
            else str(cash_ratio < cash_red or stock_ratio > stock_red).lower()
        )
        risk_rows.append(
            {
                "scenario": row["scenario"],
                "trade_date": row["trade_date"],
                "cash_ratio": "" if cash_ratio is None else str(cash_ratio),
                "stock_to_nav": "" if stock_ratio is None else str(stock_ratio),
                "account_red": account_red,
                "complete": row["complete"],
                "missing_data_json": row["missing_data_json"],
            }
        )

    trade_stats = conn.execute(
        "SELECT COUNT(DISTINCT e.trade_id) AS trades, COUNT(DISTINCT t.symbol) AS symbols, "
        "COUNT(DISTINCT t.trade_date) AS trade_days FROM replay_events e "
        "JOIN trades t USING(trade_id) WHERE e.run_id = ? AND e.scenario = 'actual'",
        (run_id,),
    ).fetchone()
    summary = {
        "run_id": run_id,
        "input_sha256": run["input_sha256"],
        "rule_id": run["rule_id"],
        "account_id": run["account_id"],
        "date_from": run["date_from"],
        "date_to": run["date_to"],
        "sample_label": run["sample_label"],
        "status": run["status"],
        "initial_state_verified": initial_state_verified,
        "initial_state_valuation_complete": initial_valuation_complete,
        "initial_state_complete": initial_complete,
        "initial_state_missing_prices": initial_missing,
        "portfolio_replay_complete": replay_complete,
        "unique_trades": trade_stats["trades"],
        "unique_symbols": trade_stats["symbols"],
        "unique_trade_days": trade_stats["trade_days"],
        "scenarios": {row["scenario"]: row for row in scenario_rows},
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }
    _atomic_text(
        out / "run-summary.json",
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    _atomic_csv(out / "scenario-summary.csv", list(scenario_rows[0]), scenario_rows)
    _atomic_csv(
        out / "daily-equity.csv",
        list(daily_rows[0]) if daily_rows else ["scenario", "trade_date"],
        daily_rows,
    )
    _atomic_csv(
        out / "replay-events.csv",
        list(event_rows[0]) if event_rows else ["scenario", "sequence_no"],
        event_rows,
    )
    _atomic_csv(
        out / "risk-snapshots.csv",
        list(risk_rows[0]) if risk_rows else ["scenario", "trade_date"],
        risk_rows,
    )

    lines = [
        "# 投资账本组合回放报告",
        "",
        f"- 运行 ID：`{run_id}`",
        f"- 规则版本：`{run['rule_id']}`",
        f"- 数据区间：`{run['date_from']}` 至 `{run['date_to']}`",
        f"- 样本标签：`{run['sample_label']}`",
        f"- 输入哈希：`{run['input_sha256']}`",
        "",
        "> 本报告验证仓位、账户风险和交易权限，不单独证明选股或择时具有 Alpha。",
        "",
        "## 场景结果",
        "",
        "| 场景 | 期末净资产 | 收益率 | 最大回撤 | 执行 | 部分 | 拦截 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in scenario_rows:
        lines.append(
            f"| {row['scenario']} | {row['ending_nav']} | {row['total_return']} | "
            f"{row['max_drawdown']} | {row['executed']} | {row['partial']} | {row['blocked']} |"
        )
    lines.extend(
        [
            "",
            "## 数据完整性",
            "",
            f"- 期初账户状态已核实：`{str(initial_state_verified).lower()}`",
            f"- 期初估值价格完整：`{str(initial_valuation_complete).lower()}`",
            f"- 期初状态可用于绩效：`{str(initial_complete).lower()}`",
            f"- 实际成交完整重放：`{str(replay_complete).lower()}`",
            f"- 初始状态缺失价格：`{', '.join(initial_missing) if initial_missing else '无'}`",
            f"- 唯一成交：`{trade_stats['trades']}`",
            f"- 唯一证券：`{trade_stats['symbols']}`",
            f"- 唯一交易日：`{trade_stats['trade_days']}`",
            "- 任何 `complete=0` 的日期均不得用于正式收益和回撤结论。",
            "",
            "## 审计文件",
            "",
        ]
    )
    if not replay_complete:
        lines.insert(
            11,
            "> **运行不完整：期初状态未经核实，或实际成交存在阻断/部分成交；所有场景收益率与最大回撤已留空，不得作为组合绩效结论。**",
        )
    lines.extend(f"- `{name}`" for name in OUTPUT_FILES if name != "report.md")
    _atomic_text(out / "report.md", "\n".join(lines) + "\n")
    return tuple(out / name for name in OUTPUT_FILES)
