"""Explicit, same-basis per-tonne aluminum scenarios, using decimal arithmetic."""

from datetime import date
from decimal import Decimal, InvalidOperation

from .macro_models import canonical_observation_hash

UNITS = {
    "aluminum": "CNY/t",
    "alumina": "CNY/t",
    "electricity": "CNY/kWh",
    "anode": "CNY/t",
    "other": "CNY/t",
    "alumina_use": "t/t",
    "power_use": "kWh/t",
    "anode_use": "t/t",
}
VERSION = "aluminum-unit-margin-v1"


def margin(scenario):
    if not isinstance(scenario, dict) or not isinstance(scenario.get("inputs", {}), dict):
        raise ValueError("expected scenario inputs object")
    facts = scenario.get("inputs", {})
    result = dict(
        model_version=VERSION,
        inputs_hash=canonical_observation_hash(scenario),
        status="incomplete",
        unit="CNY/t",
        cost=None,
        spread=None,
        missing=sorted(set(UNITS) - facts.keys()),
    )
    if set(facts) - UNITS.keys():
        raise ValueError("unknown margin input")
    if result["missing"]:
        return result
    period = date.fromisoformat(str(scenario.get("period_end", "")))
    tax = scenario.get("tax_basis")
    if tax not in ("inclusive", "exclusive") or not scenario.get("cost_scope"):
        raise ValueError("declare common tax basis and other-cost perimeter")
    numbers = {}
    for key, unit in UNITS.items():
        item = facts[key]
        if not isinstance(item, dict) or item.get("unit") != unit or not item.get("source_ref"):
            raise ValueError(f"{key}: invalid unit or missing source")
        if item.get("period_end") != period.isoformat():
            raise ValueError(f"{key}: period mismatch")
        if key not in ("alumina_use", "power_use", "anode_use") and item.get("tax_basis") != tax:
            raise ValueError(f"{key}: tax basis mismatch")
        try:
            value = Decimal(str(item["value"]))
        except (InvalidOperation, KeyError):
            raise ValueError(f"{key}: invalid decimal") from None
        if not value.is_finite() or value < 0 or (key.endswith("_use") and value == 0):
            raise ValueError(f"{key}: invalid quantity")
        numbers[key] = value
    costs = {
        name: numbers[name] * numbers[usage]
        for name, usage in (
            ("alumina", "alumina_use"),
            ("electricity", "power_use"),
            ("anode", "anode_use"),
        )
    }
    costs["other"] = numbers["other"]
    total = sum(costs.values())
    return dict(
        result,
        status="scenario",
        inputs=scenario,
        components={k: str(v) for k, v in costs.items()},
        cost=str(total),
        spread=str(numbers["aluminum"] - total),
    )
