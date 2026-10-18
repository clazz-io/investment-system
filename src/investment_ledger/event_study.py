from __future__ import annotations

import csv
import json
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from .prices import forward_metrics


BLOCKED_PERMISSIONS = {"P0禁止", "红灯禁止"}
HORIZONS = (5, 10, 20)


def _mean(values: list[Decimal]) -> str | None:
    if not values:
        return None
    return str(sum(values, start=Decimal("0")) / Decimal(len(values)))


def _summarize(rows: list[dict[str, object]]) -> dict[str, object]:
    horizons: dict[str, object] = {}
    for horizon in HORIZONS:
        status_key = f"status_{horizon}d"
        return_key = f"return_{horizon}d"
        drawdown_key = f"max_drawdown_{horizon}d"
        runup_key = f"max_runup_{horizon}d"
        mature_rows = [row for row in rows if row[status_key] == "mature"]
        returns = [Decimal(str(row[return_key])) for row in mature_rows]
        drawdowns = [Decimal(str(row[drawdown_key])) for row in mature_rows]
        runups = [Decimal(str(row[runup_key])) for row in mature_rows]
        horizons[str(horizon)] = {
            "mature": len(mature_rows),
            "pending": sum(row[status_key] == "pending" for row in rows),
            "missing": sum(row[status_key] == "missing" for row in rows),
            "return_sample_size": len(returns),
            "average_return": _mean(returns),
            "average_max_drawdown": _mean(drawdowns),
            "average_max_runup": _mean(runups),
        }
    return {
        "trade_rows": len(rows),
        "unique_symbols": len({str(row["symbol"]) for row in rows}),
        "unique_trade_days": len({str(row["trade_date"]) for row in rows}),
        "horizons": horizons,
    }


def write_event_study(
    conn: sqlite3.Connection,
    *,
    account_id: str,
    date_from: str,
    date_to: str,
    out_dir: Path | str,
) -> tuple[Path, Path, Path]:
    out = Path(out_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    trades = conn.execute(
        "SELECT trade_id, trade_date, symbol, name, business_type, trade_class, "
        "framework_permission, quantity, price, settlement_amount "
        "FROM trades WHERE account_id = ? AND trade_date BETWEEN ? AND ? "
        "AND business_type IN ('cash_buy', 'financing_buy') "
        "ORDER BY traded_at, source_row",
        (account_id, date_from, date_to),
    ).fetchall()
    details: list[dict[str, object]] = []
    for trade in trades:
        row: dict[str, object] = {
            "trade_id": trade["trade_id"],
            "trade_date": trade["trade_date"],
            "symbol": trade["symbol"],
            "name": trade["name"],
            "business_type": trade["business_type"],
            "trade_class": trade["trade_class"] or "",
            "framework_permission": trade["framework_permission"] or "unverified",
            "blocked_group": str(
                (trade["framework_permission"] or "") in BLOCKED_PERMISSIONS
            ).lower(),
            "quantity": trade["quantity"],
            "price": trade["price"],
            "amount": str(abs(Decimal(trade["settlement_amount"]))),
        }
        for horizon in HORIZONS:
            metrics = forward_metrics(
                conn,
                trade["symbol"],
                trade["trade_date"],
                Decimal(trade["price"]),
                horizon,
            )
            row[f"status_{horizon}d"] = metrics.status
            row[f"bars_available_{horizon}d"] = metrics.bars_available
            row[f"return_{horizon}d"] = (
                "" if metrics.return_pct is None else str(metrics.return_pct)
            )
            row[f"max_drawdown_{horizon}d"] = (
                "" if metrics.max_drawdown is None else str(metrics.max_drawdown)
            )
            row[f"max_runup_{horizon}d"] = (
                "" if metrics.max_runup is None else str(metrics.max_runup)
            )
        details.append(row)

    blocked = [
        row
        for row in details
        if str(row["framework_permission"]) in BLOCKED_PERMISSIONS
    ]
    summary = {
        "account_id": account_id,
        "date_from": date_from,
        "date_to": date_to,
        "window_policy": "a horizon is mature only with exactly that many future trading bars",
        "groups": {
            "all": _summarize(details),
            "blocked": _summarize(blocked),
        },
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }
    detail_path = out / "event-study.csv"
    with detail_path.open("w", encoding="utf-8-sig", newline="") as handle:
        fieldnames = list(details[0]) if details else ["trade_id"]
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(details)
    summary_path = out / "event-study-summary.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    report_path = out / "event-study-report.md"
    all20 = summary["groups"]["all"]["horizons"]["20"]
    blocked20 = summary["groups"]["blocked"]["horizons"]["20"]
    report_path.write_text(
        "\n".join(
            [
                "# 历史交易完整窗口事件研究",
                "",
                f"- 数据区间：`{date_from}` 至 `{date_to}`",
                f"- 买入成交：`{summary['groups']['all']['trade_rows']}`",
                f"- 被规则拦截组：`{summary['groups']['blocked']['trade_rows']}`",
                "",
                "> 完整20日窗口是硬条件：不足20个后续交易日的样本记为 `pending`，不进入收益、MAE/MFE或胜率统计。",
                "",
                "## 20日样本",
                "",
                "| 分组 | 成熟 | 待成熟 | 缺失 | 平均收益 | 平均最大回撤 |",
                "|---|---:|---:|---:|---:|---:|",
                f"| 全部 | {all20['mature']} | {all20['pending']} | {all20['missing']} | {all20['average_return']} | {all20['average_max_drawdown']} |",
                f"| 被拦截 | {blocked20['mature']} | {blocked20['pending']} | {blocked20['missing']} | {blocked20['average_return']} | {blocked20['average_max_drawdown']} |",
                "",
                "该结果是成交事件研究，不等同于组合净值回测，也不证明选股或择时具有稳定 Alpha。",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return detail_path, summary_path, report_path

