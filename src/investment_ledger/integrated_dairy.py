"""September-anchored integrated dairy forecast. Amounts in CNY, flows at period end."""

import json
from datetime import date
from decimal import Decimal as D

from .company_products import company_report
from .grid import number
from .ids import stable_id
from .macro_data import _as_of
from .macro_models import canonical_observation_hash
from .valuation import (
    amounts,
    discounted_value,
    factor_sweep,
    scenario_parameters,
    total,
)

MODEL = "integrated-dairy-fcff-v1"
OTHER = "其他业务"
ASSETS = ("cash", "working_assets", "plant", "deposit_pool", "investments", "other_assets")
LIABS = ("working_liabilities", "debt", "other_payables", "other_liabilities")
EQUITY = ("parent_equity", "nci")
INCOME = (
    "revenue",
    "cost",
    "selling",
    "admin",
    "rd",
    "surcharge",
    "other_net",
    "pretax",
    "tax",
    "profit",
    "parent_profit",
)
FLOW = ("opening_cash", "cfo", "cfi", "cff", "fx", "closing_cash", "capex")
PRODUCT_STEPS = {"growth": ".01", "margin": ".01", "capex_rate": ".01", "inventory_cost_ratio": ".02"}
STEPS = {
    "selling_rate": ".01",
    "admin_rate": ".005",
    "rd_rate": ".005",
    "surcharge_rate": ".005",
    "tax_rate": ".02",
    "da_rate": ".005",
    "receivables_ratio": ".01",
    "payables_cost_ratio": ".02",
    "contract_ratio": ".01",
    "cash_buffer_ratio": ".01",
    "deposit_fraction": ".05",
    "investment_recovery": ".05",
    "member_deposit_fraction": ".10",
    "borrowing_rate": ".01",
    "deposit_yield": ".005",
    "dividend_payout": ".10",
    "minority_share": ".01",
    "nci_multiple": ".10",
    "wacc": ".01",
    "terminal_growth": ".005",
    "terminal_roic": ".02",
}


def check_filing(card):
    if card.get("currency") != "CNY":
        raise ValueError("expected CNY yuan")
    if card["kind"] == "product_ytd":
        rows = card.get("products")
        if (
            not isinstance(rows, dict)
            or not rows
            or OTHER in rows
            or any(not isinstance(k, str) or not k.strip() or k.strip() != k for k in rows)
        ):
            raise ValueError("expected main business products only")
        if sum(amounts(rows, rows).values()) != number(card.get("main_revenue")):
            raise ValueError("YTD products do not reconcile")
        return
    b = amounts(card.get("balance"), ASSETS + LIABS + EQUITY)
    i = amounts(card.get("income"), INCOME, signed=True)
    c = amounts(card.get("cash_flow"), FLOW, signed=True)
    if total(b, ASSETS) != number(card.get("total_assets")) or total(b, ASSETS) != total(b, LIABS + EQUITY):
        raise ValueError("quarter balance does not reconcile")
    if (
        i["revenue"] - total(i, ("cost", "selling", "admin", "rd", "surcharge")) + i["other_net"]
        != i["pretax"]
    ):
        raise ValueError("quarter pretax does not reconcile")
    if i["pretax"] - i["tax"] != i["profit"]:
        raise ValueError("quarter profit does not reconcile")
    if (
        total(c, ("opening_cash", "cfo", "cfi", "cff", "fx")) != c["closing_cash"]
        or c["closing_cash"] != b["cash"]
    ):
        raise ValueError("quarter cash does not reconcile")
    if min(number(card.get("prior_ytd_revenue")), i["revenue"]) <= 0:
        raise ValueError("invalid turnover")
    shares = number(card.get("shares_outstanding"))
    if shares <= 0 or shares != shares.to_integral_value():
        raise ValueError("invalid shares")


def parameters(raw, products):
    p = scenario_parameters(raw, products, STEPS, PRODUCT_STEPS)
    for v in p["products"].values():
        if not (0 <= v["inventory_cost_ratio"] <= 1 and 0 <= v["capex_rate"] <= 1):
            raise ValueError("invalid product investment rate")
    return p


def revenue_bridge(annual, card, current, prior):
    if not annual["reconciled"] or annual["main"] is None or OTHER in annual["products"]:
        raise ValueError("expected reconciled main and other business accounts")
    names = set(annual["products"])
    if names != set(current["products"]) or names != set(prior["products"]):
        raise ValueError("product scopes changed across periods")
    full = dict(annual["products"], **{OTHER: annual["other_business"]})

    def with_other(report, group):
        rows = amounts(report["products"], names)
        rows[OTHER] = number(group) - sum(rows.values())
        if min(rows.values()) < 0:
            raise ValueError("YTD products exceed group revenue")
        return rows

    new = with_other(current, card["income"]["revenue"])
    old = with_other(prior, card["prior_ytd_revenue"])
    result = {k: {"ytd": new[k], "prior_q4": D(v["revenue"]) - old[k]} for k, v in full.items()}
    if any(v["prior_q4"] < 0 for v in result.values()):
        raise ValueError("prior YTD exceeds annual product revenue")
    return result


def project(products, card, p):
    b = amounts(card["balance"], ASSETS + LIABS + EQUITY)
    initial = b.copy()
    shares = number(card["shares_outstanding"])
    ltm = {k: v["ytd"] + v["prior_q4"] for k, v in products.items()}
    annual = ltm.copy()
    ltm_total = sum(ltm.values())
    if ltm_total <= 0:
        raise ValueError("need positive trailing revenue")
    # Product opening NWC is unavailable. Allocate opening balances using LTM turnover,
    # then roll forward each product's own inventory and other operating exposures.
    net_wc = {k: (b["working_assets"] - b["working_liabilities"]) * r / ltm_total for k, r in ltm.items()}
    reserve = {k: r * p["cash_buffer_ratio"] for k, r in ltm.items()}
    opening_buffer = sum(reserve.values())
    if opening_buffer > b["cash"]:
        raise ValueError("opening reserve exceeds cash")
    deposits = b["deposit_pool"] * p["deposit_fraction"]
    member_deposits = b["other_payables"] * p["member_deposit_fraction"]
    explicit, years = D(0), []
    for n in range(5):
        duration = D("0.25") if n == 0 else D(1)
        end = b.copy()
        rows = {}
        for k, r in p["products"].items():
            sales = (products[k]["prior_q4"] if n == 0 else annual[k]) * (1 + r["growth"])
            annual[k] = sales + (products[k]["ytd"] if n == 0 else 0)
            cost = sales * (1 - r["margin"])
            annual_cost_proxy = annual[k] * (1 - r["margin"])
            working_assets = (
                annual[k] * p["receivables_ratio"] + annual_cost_proxy * r["inventory_cost_ratio"]
            )
            working_liabs = annual[k] * p["contract_ratio"] + annual_cost_proxy * p["payables_cost_ratio"]
            delta_wc = working_assets - working_liabs - net_wc[k]
            delta_reserve = annual[k] * p["cash_buffer_ratio"] - reserve[k]
            net_wc[k], reserve[k] = working_assets - working_liabs, annual[k] * p["cash_buffer_ratio"]
            expenses = {key: sales * p[key + "_rate"] for key in ("selling", "admin", "rd", "surcharge")}
            ebit = sales - cost - sum(expenses.values())
            da, capex = sales * p["da_rate"], sales * r["capex_rate"]
            rows[k] = dict(
                revenue=sales,
                full_year_revenue=annual[k],
                cost=cost,
                gross=sales - cost,
                **expenses,
                ebit=ebit,
                da=da,
                capex=capex,
                working_assets=working_assets,
                working_liabilities=working_liabs,
                change_working_capital=delta_wc,
                change_reserve=delta_reserve,
                net_plant_addition=capex - da,
            )

        ebit = sum(row["ebit"] for row in rows.values())
        op_tax = max(ebit, 0) * p["tax_rate"]
        # Share the consolidated tax shield only when the group has taxable operating profit.
        for row in rows.values():
            row["operating_tax"] = row["ebit"] * p["tax_rate"] if ebit > 0 else D(0)
            row["operating_cash"] = (
                row["ebit"] - row["operating_tax"] + row["da"] - row["change_working_capital"]
            )
            row["fcff"] = row["operating_cash"] - row["capex"] - row["change_reserve"]
        totals = {k: sum(row[k] for row in rows.values()) for k in next(iter(rows.values()))}
        interest = (b["debt"] + member_deposits) * p["borrowing_rate"] * duration
        deposit_income = deposits * p["deposit_yield"] * duration
        pretax = ebit - interest + deposit_income
        tax = max(pretax, 0) * p["tax_rate"]
        profit = pretax - tax
        payout = max(profit, 0) * p["dividend_payout"]
        # Forecast under PRC cash flow classifications: interest paid in financing and deposit income in investing.
        cfo = profit + interest - deposit_income + totals["da"] - totals["change_working_capital"]
        cfi = deposit_income - totals["capex"]
        cff = -interest - payout
        end["cash"] += cfo + cfi + cff
        end["working_assets"], end["working_liabilities"] = (
            totals["working_assets"],
            totals["working_liabilities"],
        )
        end["plant"] += totals["net_plant_addition"]
        end["parent_equity"] += (profit - payout) * (1 - p["minority_share"])
        end["nci"] += (profit - payout) * p["minority_share"]
        gap = total(end, ASSETS) - total(end, LIABS + EQUITY)
        fcff = totals["fcff"]
        cash_bridge = cfo - totals["capex"] + tax - op_tax - totals["change_reserve"]
        if abs(gap) > D(".01") or abs(fcff - cash_bridge) > D(".01"):
            raise ValueError("projected statements or product FCFF do not reconcile")
        if min(end["cash"] - sum(reserve.values()), end["plant"], end["nci"]) < 0:
            raise ValueError("scenario requires additional financing or assets")
        t = D(n) + D(".25")
        pv = fcff / (1 + p["wacc"]) ** t
        explicit += pv
        income = {k: totals[k] for k in ("revenue", "cost", "gross", "selling", "admin", "rd", "surcharge")}
        income.update(
            ebit=ebit,
            interest=interest,
            deposit_income=deposit_income,
            pretax=pretax,
            tax=tax,
            profit=profit,
            parent_profit=profit * (1 - p["minority_share"]),
            nci_profit=profit * p["minority_share"],
        )
        years.append(
            {
                "year": date.fromisoformat(card["period_end"]).year + n,
                "months": int(12 * duration),
                "products": rows,
                "income": income,
                "balance": end,
                "balance_gap": gap,
                "operating_tax": op_tax,
                "cashflow": {
                    "opening": b["cash"],
                    "closing": end["cash"],
                    "cfo": cfo,
                    "cfi": cfi,
                    "cff": cff,
                    "da": totals["da"],
                    "capex": totals["capex"],
                    "change_working_capital": totals["change_working_capital"],
                    "operating_reserve_change": totals["change_reserve"],
                },
                "fcff": fcff,
                "fcff_pv": pv,
            }
        )
        b = end
    bridge = {
        "excess_cash": initial["cash"] - opening_buffer,
        "deposits": deposits,
        "investments": initial["investments"] * p["investment_recovery"],
        "debt": -initial["debt"],
        "member_deposits": -member_deposits,
        "nci": -initial["nci"] * p["nci_multiple"],
    }
    return discounted_value(years, explicit, t, ebit - op_tax, bridge, shares, p)


def reviewed(conn, kind, symbol, period, cutoff):
    row = conn.execute(
        "SELECT content_markdown, content_sha256 FROM documents WHERE kind=? AND subject_id=? "
        "AND document_key=? AND created_at<=? ORDER BY version DESC LIMIT 1",
        (kind, symbol, stable_id(kind, symbol, period), cutoff),
    ).fetchone()
    if not row or json.loads(row[0])["verification_status"] != "verified":
        raise ValueError(f"missing reviewed {kind} for {symbol} at {period}")
    card = json.loads(row[0])
    check_filing(card)
    return card, row[1]


def integrated_report(conn, symbol, cutoff, inputs, path):
    if not isinstance(inputs, dict) or inputs.get("symbol") != symbol:
        raise ValueError("valuation assumptions outside target mandate")
    anchor = date.fromisoformat(inputs.get("anchor", ""))
    if (anchor.month, anchor.day) != (9, 30) or _as_of(inputs.get("assumed_at")) > _as_of(cutoff):
        raise ValueError("invalid quarter or assumptions unavailable at cutoff")
    if set(inputs.get("scenarios", {})) != {"bear", "base", "bull"}:
        raise ValueError("expected bear, base and bull assumptions")
    annual = company_report(conn, symbol, cutoff, f"{anchor.year - 1}-12-31")
    if (annual["status"] != "reconciled"
            or annual["annual"][-1].get("disclosure", {}).get("kind") == "inventory_write_down"):
        raise ValueError("missing reconciled annual accounts")
    card, q = reviewed(conn, "valuation_quarter", symbol, anchor.isoformat(), cutoff)
    new, y = reviewed(conn, "product_ytd", symbol, anchor.isoformat(), cutoff)
    old, o = reviewed(conn, "product_ytd", symbol, f"{anchor.year - 1}-09-30", cutoff)
    products = revenue_bridge(annual["annual"][-1], card, new, old)
    pars = {k: parameters(v, products) for k, v in inputs["scenarios"].items()}
    results = {k: project(products, card, v) for k, v in pars.items()}
    runs = factor_sweep(
        products,
        card,
        pars["base"],
        results["base"]["cny_per_share"],
        STEPS,
        parameters,
        project,
        PRODUCT_STEPS,
    )
    receipts = {"annual": annual["accounting_inputs_hash"], "quarter": q, "current_ytd": y, "prior_ytd": o}
    digest = canonical_observation_hash(
        {"receipts": receipts, "assumptions": inputs, "model": MODEL, "mandate": path["rules_hash"]}
    )
    return json.loads(
        json.dumps(
            {
                "model": MODEL,
                "symbol": symbol,
                "anchor": anchor.isoformat(),
                "as_of": cutoff,
                "currency": "CNY",
                "inputs_hash": digest,
                "receipts": receipts,
                "products": products,
                "scenarios": results,
                "sensitivity": runs,
                "undisclosed": annual.get("undisclosed", {}),
                "allocation_basis": "forecast: product margin and capex; common expenses by revenue; opening operating balances by trailing revenue; subsequent balances by turnover",
            },
            default=str,
        )
    )
