"""Verified public procurement lots and consolidated financial comparisons."""

from datetime import date
from decimal import Decimal, InvalidOperation
import re

from .ids import stable_id

METRICS = {"revenue", "cost_of_sales", "operating_cashflow", "receivables", "orders"}
STAGES = {"tender", "preferred_bidder", "award", "contract", "delivery"}


def number(value, signed=False):
    if not isinstance(value, str):
        raise ValueError("financial amounts must be decimal strings")
    try:
        result = Decimal(value)
    except InvalidOperation:
        raise ValueError("invalid decimal") from None
    if not result.is_finite() or (not signed and result < 0):
        raise ValueError("invalid monetary amount")
    return result


def filing_key(card, *, consumer=False):
    kinds = ("consumer_operations",) if consumer else ("financial", "procurement")
    if not isinstance(card, dict) or card.get("kind") not in kinds:
        raise ValueError("unsupported filing kind for this industry")
    for field in ("symbol", "source_url", "locator", "period_end", "currency"):
        if not isinstance(card.get(field), str) or not card[field].strip():
            raise ValueError(f"missing {field}")
    if not re.fullmatch(r"\d{6}\.(?:SH|SZ)", card["symbol"]) or card["currency"] != "CNY":
        raise ValueError("expected mainland symbol and CNY amounts in yuan")
    date.fromisoformat(card["period_end"])
    if not re.fullmatch(
        r"https://static\.cninfo\.com\.cn/finalpage/\d{4}-\d{2}-\d{2}/\d+\.pdf",
        card["source_url"],
        re.IGNORECASE,
    ):
        raise ValueError("expected official CNINFO disclosure URL")
    if consumer:
        from .consumer import operations_key

        return operations_key(card)
    if card["kind"] == "procurement":
        fields = ("batch", "lot", "category", "awardee_scope", "stage")
        if any(not isinstance(card.get(k), str) or not card[k].strip() for k in fields):
            raise ValueError("missing lot identity")
        if card["stage"] not in STAGES:
            raise ValueError("unknown procurement stage")
        if card.get("amount") is None and card.get("quantity") is None:
            raise ValueError("lot requires a disclosed amount or quantity")
        if card.get("amount") is not None:
            number(card["amount"])
        if card.get("quantity") is not None:
            if number(card["quantity"]) <= 0 or not card.get("quantity_unit"):
                raise ValueError("disclosed quantity requires positive value and unit")
        return stable_id("lot", card["symbol"], *(card[k] for k in fields))
    if card["kind"] != "financial" or card.get("scope") != "consolidated_ytd":
        raise ValueError("expected consolidated year-to-date financials")
    if not isinstance(card.get("metrics"), dict) or not card["metrics"] or set(card["metrics"]) - METRICS:
        raise ValueError("missing or unsupported financial metric")
    for key, pair in card["metrics"].items():
        if not isinstance(pair, dict) or set(pair) != {"current", "comparable", "basis"}:
            raise ValueError("each metric requires current and comparable amounts with a basis")
        expected = "prior_year_end" if key == "receivables" else "prior_year_same_period"
        if pair["basis"] != expected:
            raise ValueError(f"{key}: incomparable periods")
        for field in ("current", "comparable"):
            number(pair[field], signed=key == "operating_cashflow")
    return stable_id("financial", card["symbol"], card["scope"], card["period_end"])


def quality(metrics):
    changes = {}
    for key, pair in metrics.items():
        changes[key] = str(Decimal(pair["current"]) - Decimal(pair["comparable"]))
    margins = {}
    if "revenue" in metrics and "cost_of_sales" in metrics:
        for field in ("current", "comparable"):
            revenue = Decimal(metrics["revenue"][field])
            if revenue > 0:
                margins[field] = (revenue - Decimal(metrics["cost_of_sales"][field])) * 100 / revenue
    if len(margins) == 2:
        changes["gross_margin_pp"] = str(round(margins["current"] - margins["comparable"], 4))
    directions = [
        Decimal(changes[k]) for k in ("orders", "gross_margin_pp", "operating_cashflow") if k in changes
    ]
    state = "insufficient_evidence"
    if any(x < 0 for x in directions) and any(x > 0 for x in directions):
        state = "mixed"
    elif len(directions) == 3:
        state = "improving" if all(x > 0 for x in directions) else "review"
    return dict(
        direction=state, change=changes, gross_margin_pct={k: str(round(v, 4)) for k, v in margins.items()}
    )


def lot_summary(cards):
    totals = {}
    for card in cards:
        if card["kind"] != "procurement":
            continue
        if card.get("amount") is not None and card.get("quantity") and card.get("uniform_specification"):
            card["unit_price_cny"] = str(number(card["amount"]) / number(card["quantity"]))
        else:
            card["unit_price_cny"] = None
        key = (card["symbol"], card["stage"], card["batch"])
        entry = totals.setdefault(key, {"lots": 0, "with_amount": 0, "amount": Decimal(0)})
        entry["lots"] += 1
        if card.get("amount") is not None:
            entry["with_amount"] += 1
            entry["amount"] += number(card["amount"])
    return [
        dict(
            symbol=symbol,
            stage=stage,
            batch=batch,
            lots=row["lots"],
            lots_with_amount=row["with_amount"],
            disclosed_amount_cny=str(row["amount"]) if row["with_amount"] else None,
        )
        for (symbol, stage, batch), row in sorted(totals.items())
    ]
