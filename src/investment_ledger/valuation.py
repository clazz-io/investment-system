"""June-anchored RMB dairy DCF. Monetary inputs are yuan and rates are fractions."""

from copy import deepcopy
from datetime import date
from decimal import Decimal
import json

from .company_products import company_report
from .grid import number
from .ids import stable_id
from .macro_data import _as_of
from .macro_models import canonical_observation_hash
from .research_strategy import strategy

D = Decimal
ZERO = D(0)
HALF = D("0.5")
MODEL = "dairy-fcff-v1"
ASSETS = (
    "cash",
    "term_deposits",
    "structured_deposits",
    "restricted_cash",
    "inventory",
    "receivables",
    "prepayments",
    "fixed_assets",
    "herd",
    "other_assets",
)
LIABS = ("payables", "accruals", "debt", "leases", "other_liabilities")
EQUITY = ("parent_equity", "nci")
INCOME = (
    "revenue",
    "cost",
    "gross",
    "selling",
    "admin",
    "other_income",
    "other_expense",
    "finance",
    "associate_loss",
    "herd_loss",
    "pretax",
    "tax",
    "profit",
    "parent_profit",
)
CASH_FLOW = (
    "opening_cash",
    "cfo",
    "cfi",
    "cff",
    "fx",
    "closing_cash",
    "da",
    "fixed_capex",
    "asset_acquisition",
    "herd_purchases",
    "herd_disposals",
)
# Each named perturbation is a change in an input fraction, not a forecast probability.
STEPS = {
    "selling_rate": ".01",
    "admin_rate": ".005",
    "other_operating_rate": ".005",
    "herd_loss_rate": ".005",
    "herd_reinvestment_rate": ".005",
    "da_rate": ".005",
    "capex_rate": ".01",
    "tax_rate": ".02",
    "borrowing_rate": ".01",
    "deposit_yield": ".005",
    "dividend_payout": ".10",
    "inventory_cost_ratio": ".02",
    "receivables_ratio": ".01",
    "prepayments_ratio": ".01",
    "payables_cost_ratio": ".02",
    "accruals_ratio": ".02",
    "cash_buffer_ratio": ".01",
    "structured_recovery": ".05",
    "nci_multiple": ".10",
    "wacc": ".01",
    "terminal_growth": ".005",
    "terminal_roic": ".02",
}


def amounts(raw, fields, *, signed=False):
    if not isinstance(raw, dict) or set(raw) != set(fields):
        raise ValueError(f"expected exactly {', '.join(fields)}")
    return {k: number(raw[k], signed=signed) for k in fields}


def total(row, fields):
    return sum(row[k] for k in fields)


def check_interim(card):
    if card.get("currency") != "CNY":
        raise ValueError("expected CNY yuan")
    b = amounts(card.get("balance"), ASSETS + LIABS + EQUITY)
    i = amounts(card.get("income"), INCOME, signed=True)
    c = amounts(card.get("cash_flow"), CASH_FLOW, signed=True)
    if not (total(b, ASSETS) == number(card.get("total_assets")) == total(b, LIABS + EQUITY)):
        raise ValueError("opening balance sheet does not reconcile")
    if i["revenue"] - i["cost"] != i["gross"] or i["pretax"] - i["tax"] != i["profit"]:
        raise ValueError("interim gross or net income does not reconcile")
    if (
        i["gross"]
        + i["other_income"]
        - total(i, ("selling", "admin", "other_expense", "finance", "associate_loss", "herd_loss"))
        != i["pretax"]
    ):
        raise ValueError("interim pretax income does not reconcile")
    if (
        total(c, ("opening_cash", "cfo", "cfi", "cff", "fx")) != c["closing_cash"]
        or c["closing_cash"] != b["cash"]
    ):
        raise ValueError("cash flow statement does not tie to cash on the same basis")
    if number(card.get("prior_h1_revenue")) <= 0 or i["revenue"] <= 0:
        raise ValueError("missing positive turnover for both interim periods")
    shares, treasury = (number(card.get(k)) for k in ("issued_shares", "treasury_shares"))
    if shares <= treasury or shares != shares.to_integral_value() or treasury != treasury.to_integral_value():
        raise ValueError("invalid outstanding shares")


def parameters(raw, product_names):
    return scenario_parameters(raw, product_names, STEPS)


def scenario_parameters(raw, product_names, steps, product_fields=("growth", "margin")):
    if (
        not isinstance(raw, dict)
        or set(raw) != {"products", *steps}
        or not isinstance(raw["products"], dict)
        or set(raw["products"]) != set(product_names)
    ):
        raise ValueError("scenario must cover all and only the reported products and required drivers")
    p = {k: number(raw[k], signed=True) for k in steps}
    p["products"] = {k: amounts(v, product_fields, signed=True) for k, v in raw["products"].items()}
    for v in p["products"].values():
        if v["growth"] <= -1 or not -1 <= v["margin"] <= 1:
            raise ValueError("invalid growth or margin")
    if not (0 <= p["terminal_growth"] < min(p["wacc"], p["terminal_roic"])):
        raise ValueError("terminal growth must be below WACC and ROIC")
    for k in steps:
        if k == "other_operating_rate":
            continue
        if p[k] < 0 or (k not in ("nci_multiple",) and p[k] > 1):
            raise ValueError(f"invalid {k}")
    return p


def project(products, card, p):
    b = amounts(card["balance"], ASSETS + LIABS + EQUITY)
    initial = b.copy()
    shares = number(card["issued_shares"]) - number(card["treasury_shares"])
    start_year = date.fromisoformat(card["period_end"]).year
    history = amounts(card["income"], INCOME, signed=True)
    if history["profit"] <= 0 or not 0 <= history["parent_profit"] <= history["profit"]:
        raise ValueError("need a reviewed sustainable minority profit allocation")
    minority = 1 - history["parent_profit"] / history["profit"]
    annual_sales = {k: D(v["revenue"]) for k, v in products.items()}
    # LTM seasonality: reported prior FY + current H1 - prior H1, with no assumed H1 product split.
    opening_buffer = (sum(annual_sales.values()) + history["revenue"] - number(card["prior_h1_revenue"])) * p[
        "cash_buffer_ratio"
    ]
    buffer = opening_buffer
    if buffer > b["cash"]:
        raise ValueError("opening cash below operating reserve")
    years, explicit = [], ZERO
    for n in range(5):
        weight = HALF if n == 0 else D(1)
        discounted_years = D(n) + HALF
        product_rows = {}
        for k, rates in p["products"].items():
            annual_sales[k] *= 1 + rates["growth"]
            product_rows[k] = {"revenue": annual_sales[k], "gross": annual_sales[k] * rates["margin"]}
        fy_revenue = sum(annual_sales.values())
        fy_gross = sum(v["gross"] for v in product_rows.values())
        revenue = fy_revenue - (history["revenue"] if not n else 0)
        gross = fy_gross - (history["gross"] if not n else 0)
        if revenue <= 0 or gross > revenue:
            raise ValueError("annual plan inconsistent with realized interim results")
        selling, admin, other_op, herd_loss = (
            revenue * p[k] for k in ("selling_rate", "admin_rate", "other_operating_rate", "herd_loss_rate")
        )
        ebit = gross - selling - admin + other_op - herd_loss
        interest = total(b, ("debt", "leases")) * p["borrowing_rate"] * weight
        investment_income = total(b, ("term_deposits", "structured_deposits")) * p["deposit_yield"] * weight
        pretax = ebit - interest + investment_income
        tax = max(pretax, ZERO) * p["tax_rate"]
        profit = pretax - tax
        operating_tax = max(ebit, ZERO) * p["tax_rate"]
        da, capex, herd_invest = (revenue * p[k] for k in ("da_rate", "capex_rate", "herd_reinvestment_rate"))
        end = b.copy()
        fy_cost = fy_revenue - fy_gross
        for k, base, ratio in (
            ("inventory", fy_cost, "inventory_cost_ratio"),
            ("receivables", fy_revenue, "receivables_ratio"),
            ("prepayments", fy_revenue, "prepayments_ratio"),
            ("payables", fy_cost, "payables_cost_ratio"),
            ("accruals", fy_revenue, "accruals_ratio"),
        ):
            end[k] = base * p[ratio]
        wc = sum(end[k] - b[k] for k in ("inventory", "receivables", "prepayments")) - sum(
            end[k] - b[k] for k in ("payables", "accruals")
        )
        next_buffer = fy_revenue * p["cash_buffer_ratio"]
        buffer_change = next_buffer - buffer
        end["fixed_assets"] += capex - da
        end["herd"] += herd_invest - herd_loss
        payout = max(profit, ZERO) * p["dividend_payout"]
        end["nci"] += (profit - payout) * minority
        end["parent_equity"] += (profit - payout) * (1 - minority)
        cfo = profit + da + herd_loss - wc
        cfi = -capex - herd_invest
        end["cash"] += cfo + cfi - payout
        balance_gap = total(end, ASSETS) - total(end, LIABS + EQUITY)
        if abs(balance_gap) > D("0.01"):
            raise ValueError("projected statement imbalance")
        if min(end["herd"], end["fixed_assets"], end["cash"] - next_buffer) < 0:
            raise ValueError("scenario needs an explicit asset or financing plan")
        fcff = ebit - operating_tax + da + herd_loss - wc - capex - herd_invest - buffer_change
        cash_bridge = cfo + cfi + interest - investment_income + tax - operating_tax - buffer_change
        if abs(fcff - cash_bridge) > D(".01"):
            raise ValueError("FCFF does not reconcile")
        pv = fcff / (1 + p["wacc"]) ** discounted_years
        explicit += pv
        years.append(
            dict(
                year=start_year + n,
                months=int(weight * 12),
                full_year_products=product_rows,
                income=dict(
                    revenue=revenue,
                    cost=revenue - gross,
                    gross=gross,
                    selling=selling,
                    admin=admin,
                    other_operating=other_op,
                    herd_loss=herd_loss,
                    ebit=ebit,
                    interest=interest,
                    investment_income=investment_income,
                    pretax=pretax,
                    tax=tax,
                    profit=profit,
                    parent_profit=profit * (1 - minority),
                    nci_profit=profit * minority,
                ),
                balance=end,
                balance_gap=balance_gap,
                cashflow=dict(
                    opening=b["cash"],
                    cfo=cfo,
                    cfi=cfi,
                    cff=-payout,
                    closing=end["cash"],
                    da=da,
                    change_working_capital=wc,
                    capex=capex,
                    net_herd_investment=herd_invest,
                    operating_reserve_change=buffer_change,
                ),
                fcff=fcff,
                fcff_pv=pv,
                operating_tax=operating_tax,
            )
        )
        buffer, b = next_buffer, end
    bridge = dict(
        excess_cash=initial["cash"] - opening_buffer,
        term_deposits=initial["term_deposits"],
        structured_deposits=initial["structured_deposits"] * p["structured_recovery"],
        debt=-initial["debt"],
        leases=-initial["leases"],
        nci=-initial["nci"] * p["nci_multiple"],
    )
    return discounted_value(years, explicit, discounted_years, ebit - operating_tax, bridge, shares, p)


def ordinary_share_value(enterprise_value, equity_adjustments, shares):
    residual = enterprise_value + equity_adjustments
    if enterprise_value <= 0 or residual <= 0:
        return dict(cny_per_share=None, valuation_status="distress_valuation_required",
                    equity_bridge_residual_cny=residual)
    return {"cny_per_share": residual / shares}


def discounted_value(years, explicit, discounted_years, operating_profit_after_tax, bridge, shares, p):
    growth = p["terminal_growth"]
    nopat = operating_profit_after_tax * (1 + growth)
    terminal_fcff = nopat * (1 - growth / p["terminal_roic"])
    if terminal_fcff <= 0:
        raise ValueError("terminal cash flow requires a sustainable profitable steady state")
    terminal_pv = terminal_fcff / (p["wacc"] - growth) / (1 + p["wacc"]) ** discounted_years
    ev = explicit + terminal_pv
    adjustments = sum(bridge.values())
    equity = ordinary_share_value(ev, adjustments, shares)
    # Stress the transition into perpetuity by carrying the final explicit cash conversion forward.
    continuation_fcff = years[-1]["fcff"] * (1 + growth)
    continuation_pv = continuation_fcff / (p["wacc"] - growth) / (1 + p["wacc"]) ** discounted_years
    return dict(
        years=years,
        pv_explicit=explicit,
        terminal_fcff=terminal_fcff,
        pv_terminal=terminal_pv,
        terminal_ev_fraction=terminal_pv / ev if ev > 0 else None,
        enterprise_value=ev,
        equity_bridge=bridge,
        parent_equity_value=ev + adjustments if equity["cny_per_share"] is not None else None,
        shares_outstanding=shares,
        **equity,
        terminal_continuation={
            "next_fcff": continuation_fcff,
            **ordinary_share_value(explicit + continuation_pv, adjustments, shares),
        },
    )


def sensitivities(products, card, base, unit_value):
    return factor_sweep(products, card, base, unit_value, STEPS, parameters, project)


def factor_sweep(products, card, base, unit_value, steps, validate, forecast, product_steps=None):
    result = []
    factors = [(k, None, D(v)) for k, v in steps.items()]
    product_steps = product_steps or {"growth": ".01", "margin": ".01"}
    factors += [(driver, k, D(step)) for k in products for driver, step in product_steps.items()]
    for driver, product, step in factors:
        moves, excluded = {}, {}
        for direction, sign in (("down", -1), ("up", 1)):
            if unit_value is None:
                moves[direction] = None
                excluded[direction] = "base scenario requires distress valuation"
                continue
            params = deepcopy(base)
            values = params if product is None else params["products"][product]
            values[driver] += step * sign
            try:
                raw = json.loads(json.dumps(params, default=str))
                scenario = forecast(products, card, validate(raw, products))
                if scenario["cny_per_share"] is None:
                    moves[direction] = None
                    excluded[direction] = "perturbed scenario requires distress valuation"
                else:
                    moves[direction] = scenario["cny_per_share"] - unit_value
            except ValueError as exc:
                moves[direction] = None
                excluded[direction] = str(exc)
        valid = [abs(v) for v in moves.values() if v is not None]
        result.append(
            dict(
                driver=driver,
                product=product,
                step=step,
                **moves,
                excluded=excluded,
                max_abs=max(valid, default=None),
            )
        )
    return sorted(result, key=lambda r: r["max_abs"] if r["max_abs"] is not None else -1, reverse=True)


def valuation_report(conn, symbol, as_of, inputs):
    cutoff = _as_of(as_of).isoformat()
    path = strategy("consumer", "dairy", symbol, as_of=cutoff)
    if path["target"].get("valuation_model") == "integrated-dairy-fcff-v1":
        from .integrated_dairy import integrated_report

        return integrated_report(conn, symbol, cutoff, inputs, path)

    if (
        not isinstance(inputs, dict)
        or path["target"].get("valuation_model") != MODEL
        or inputs.get("symbol") != symbol
    ):
        raise ValueError("valuation model or assumptions outside target mandate")
    if set(inputs.get("scenarios", {})) != {"bear", "base", "bull"}:
        raise ValueError("expected bear, base and bull assumptions")
    period = date.fromisoformat(inputs.get("anchor", ""))
    if _as_of(inputs.get("assumed_at")) > _as_of(cutoff):
        raise ValueError("assumptions unavailable at cutoff")
    key = stable_id("valuation-interim", symbol, period.isoformat())
    row = conn.execute(
        "SELECT content_markdown,content_sha256 FROM documents WHERE kind='valuation_interim' "
        "AND subject_id=? AND document_key=? AND created_at<=? ORDER BY version DESC LIMIT 1",
        (symbol, key, cutoff),
    ).fetchone()
    if not row:
        raise ValueError("missing interim filing at cutoff")
    card = json.loads(row[0])
    if card["verification_status"] != "verified":
        raise ValueError("interim filing requires review")
    check_interim(card)
    annual = company_report(conn, symbol, cutoff, f"{period.year - 1}-12-31")
    if (annual["status"] != "reconciled" or annual["annual"][-1]["main"] is not None
            or annual["annual"][-1].get("disclosure", {}).get("kind") == "inventory_write_down"):
        raise ValueError("need reconciled full consolidated product accounts for the preceding year")
    products = annual["annual"][-1]["products"]
    scenarios = {k: parameters(v, products) for k, v in inputs["scenarios"].items()}
    results = {k: project(products, card, v) for k, v in scenarios.items()}
    runs = sensitivities(products, card, scenarios["base"], results["base"]["cny_per_share"])
    inputs_hash = canonical_observation_hash(
        dict(
            assumptions=inputs,
            annual=annual["accounting_inputs_hash"],
            interim=row[1],
            mandate=path["rules_hash"],
            model=MODEL,
        )
    )
    return json.loads(
        json.dumps(
            dict(
                model=MODEL,
                symbol=symbol,
                anchor=period.isoformat(),
                as_of=cutoff,
                currency="CNY",
                inputs_hash=inputs_hash,
                annual_hash=annual["accounting_inputs_hash"],
                interim_receipt=row[1],
                scenarios=results,
                sensitivity=runs,
            ),
            default=str,
        )
    )
