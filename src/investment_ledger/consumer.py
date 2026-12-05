"""Annual product sell-in and company cash flow, with explicit measurement scopes."""

from datetime import date
from decimal import Decimal

from .company_products import compare_volume, required_text
from .grid import number
from .ids import stable_id

# Keys encode unit and scope so a product balance cannot stand in for store inventory.
MEASURES = {
    "product_output_t": ("公司产品产量", "吨"),
    "product_sales_t": ("公司产品销量", "吨"),
    "product_stock_t": ("公司期末产品库存", "吨"),
    "product_revenue_cny": ("产品主营业务收入", "元"),
    "group_operating_cashflow_cny": ("集团经营活动现金流量净额", "元"),
}


def operations_key(card):
    product = card.get("product")
    if not isinstance(product, str) or not product.strip() or product != product.strip():
        raise ValueError("expected a product name")
    period = date.fromisoformat(card["period_end"])
    if (period.month, period.day) != (12, 31):
        raise ValueError("consumer comparison requires a December year-end")
    metrics = card.get("metrics")
    if not isinstance(metrics, dict) or not metrics or metrics.keys() - MEASURES.keys():
        raise ValueError("expected scoped consumer measures")
    if "volume_basis" in card:
        required_text(card, "volume_basis")
    if "volume_unit" in card and card["volume_unit"] != "吨":
        raise ValueError("product_sales_t requires volume_unit 吨")
    if "volume_yoy_pct" in card:
        number(card["volume_yoy_pct"], signed=True)
    for name, value in metrics.items():
        number(value, signed=name == "group_operating_cashflow_cny")
    return stable_id("consumer_operations", card["symbol"], product, card["period_end"])


def product_values(row):
    metrics = dict(row.get("metrics", {}))
    volume = Decimal(metrics.get("product_sales_t", "0"))
    if volume and "product_revenue_cny" in metrics:
        metrics["unit_revenue"] = str(round(Decimal(metrics["product_revenue_cny"]) / volume, 4))
    return metrics


def sales_volume(card):
    unit = card.get("volume_unit", "吨")
    return {
        "volume": card.get("metrics", {}).get("product_sales_t"),
        "volume_unit": unit if unit == "吨" else None,
        "volume_basis": card.get("volume_basis"),
        "volume_yoy_pct": card.get("volume_yoy_pct"),
    }


def annual_comparisons(cards):
    by_period = {(c["symbol"], c.get("segment") or "", c["product"], c["period_end"]): c for c in cards}
    result = []
    measures = dict(MEASURES, unit_revenue=("产品平均单位收入（含结构影响）", "元/吨"))
    for (symbol, segment, product, end), card in sorted(by_period.items()):
        previous_end = f"{int(end[:4]) - 1:04d}-12-31"
        previous = by_period.get((symbol, segment, product, previous_end), {})
        present, prior = product_values(card), product_values(previous)
        volume = compare_volume(sales_volume(card), sales_volume(previous))
        for key, (name, unit) in measures.items():
            current = present.get(key)
            base = prior.get(key)
            percent = difference = None
            uses_sales = key in ("product_sales_t", "unit_revenue")
            eligible = not uses_sales or volume["status"] == "comparable" or volume["reasons"] == ["zero_base"]
            if eligible and base is not None and current is not None:
                change = Decimal(current) - Decimal(base)
                difference = str(change)
                if Decimal(base) > 0:
                    percent = str(round(change * 100 / Decimal(base), 2))
            row = dict(
                symbol=symbol,
                segment=segment,
                product=product,
                period=end,
                previous_period=previous_end,
                metric=key,
                name=name,
                unit=unit,
                current=current,
                comparable=base if eligible else None,
                difference=difference,
                percent=percent,
            )
            if key == "product_sales_t":
                row["volume_comparison"] = {k: str(v) if isinstance(v, Decimal) else v for k, v in volume.items()}
            result.append(row)
    return result
