"""Run with personal-finance's Python. Only an aggregate reading leaves that application."""

import argparse
from contextlib import closing
import json
import os
from pathlib import Path

CONTRACT = "personal-finance.mobile.v1"


def project(period, assets, reserve, *, synthetic, liabilities):
    """Allow-list the three reports. Never serialize source rows or free-form issue text."""
    day = period["as_of"]
    report = period["report"]
    bridge = period["bridge"]
    if (
        any(r["currency"] != "CNY" for r in (assets, reserve, report))
        or report["month"] != day[:7]
        or bridge["month"] != day[:7]
        or assets["as_of"] != day
        or reserve["as_of"] != day
    ):
        raise ValueError("报表币种或日期不一致")
    # Cash movements are already signed by insights.cash_factors. Keep other accounts anonymous.
    factors = period["cash_factors"]
    transfer = factors.get("_clearing", {}).get("amount_minor", 0)
    debt = sum(row["amount_minor"] for key, row in factors.items() if key in liabilities)
    other = sum(
        row["amount_minor"] for key, row in factors.items() if key != "_clearing" and key not in liabilities
    )
    if report["surplus_minor"] + transfer + debt + other != report["cash_change_minor"]:
        raise ValueError("现金变动与月报不符")
    return {
        "contract": CONTRACT,
        "synthetic": synthetic,
        "asOf": day,
        "currency": "CNY",
        "coverage": assets["coverage"],
        "status": report["status"],
        "reconciled": report["coverage"] == "reconciled",
        "net": assets["net_asset_minor"],
        "assets": assets["assets_minor"],
        "debt": assets["liabilities_minor"],
        "localNet": assets["local_net_minor"],
        "securities": assets["securities_minor"],
        "brokerDebt": assets["broker_debt_minor"],
        "brokerCash": assets["broker_cash_minor"],
        "income": report["income_minor"],
        "expense": report["expense_minor"],
        "surplus": report["surplus_minor"],
        "cashChange": report["cash_change_minor"],
        "transferCash": transfer,
        "debtCash": debt,
        "otherCash": other,
        "netChange": bridge["net_change_minor"],
        "investmentChange": bridge["investment_change_ex_flow_minor"],
        "investmentIncome": bridge["direct_investment_income_minor"],
        "opening": bridge["opening_equity_minor"],
        "revaluation": bridge["revaluation_change_minor"],
        "unexplained": bridge["unexplained_minor"],
        "available": reserve["available_minor"],
        "reserved": reserve["reserved_minor"],
        "monthly": reserve["monthly_minor"],
        "burn": reserve["burn_minor"],
        "months": reserve["months"],
        "safetyGap": bool(reserve["coverage_issues"]),
        "payments": [
            {"due": row["due"], "amount": row["amount"]}
            for row in period["obligations"]
            if row["treatment"] == "reserve"
        ],
        "expenses": [
            {"label": k, "amount": v}
            for k, v in sorted(report["categories_minor"].items(), key=lambda item: (-item[1], item[0]))
        ],
        "history": [
            {"month": row["month"], "expense": row["expense_minor"], "surplus": row["surplus_minor"]}
            for row in period["history"]
        ],
    }


def export(path, day, destination):
    # Optional dependency. The investment CLI, account database and mobile client never import wealth.
    from wealth import db, insights, reports, wealth

    target = db.private_target(destination)
    with closing(db.connect(path, readonly=True)) as connection:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        mode = connection.execute("SELECT value FROM config WHERE key='book_mode'").fetchone()
        liabilities = {
            row[0] for row in connection.execute("SELECT id FROM account WHERE kind='liability'")
        }
        payload = project(
            insights.period(connection, day),
            wealth.overview(connection, day),
            reports.reserve(connection, day),
            synthetic=bool(mode and mode[0] == "synthetic"),
            liabilities=liabilities,
        )
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    if len(data.encode("utf-8")) > 8 * 1024 * 1024:
        raise ValueError("月报超出手机读取上限")
    with os.fdopen(
        os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8"
    ) as out:
        out.write(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="导出个人财务汇总，包含金额、支出分类与预留付款日期。")
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--as-of", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    export(args.db, args.as_of, args.output)
