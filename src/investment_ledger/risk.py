from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Mapping

from .models import ZERO, PortfolioState, Position, TradeEvent


@dataclass(frozen=True)
class Rules:
    version: int
    single_stock_active_limit: Decimal
    industry_active_limit: Decimal
    industry_chain_active_limit: Decimal
    profit_driver_active_limit: Decimal
    profit_driver_absolute_limit: Decimal
    cash_target_min: Decimal
    cash_red_min: Decimal
    stock_to_nav_red_max: Decimal

    @classmethod
    def default(cls) -> "Rules":
        return cls(
            version=1,
            single_stock_active_limit=Decimal("0.08"),
            industry_active_limit=Decimal("0.20"),
            industry_chain_active_limit=Decimal("0.25"),
            profit_driver_active_limit=Decimal("0.30"),
            profit_driver_absolute_limit=Decimal("0.35"),
            cash_target_min=Decimal("0.10"),
            cash_red_min=Decimal("0.05"),
            stock_to_nav_red_max=Decimal("1.10"),
        )

    @classmethod
    def from_payload(cls, payload: Mapping[str, object]) -> "Rules":
        fields = (
            "version",
            "single_stock_active_limit",
            "industry_active_limit",
            "industry_chain_active_limit",
            "profit_driver_active_limit",
            "profit_driver_absolute_limit",
            "cash_target_min",
            "cash_red_min",
            "stock_to_nav_red_max",
        )
        missing = set(fields) - set(payload)
        unknown = set(payload) - set(fields) - {"rule_id"}
        if missing or unknown:
            raise ValueError(
                "invalid rules payload fields: missing="
                + ",".join(sorted(missing))
                + "; unknown="
                + ",".join(sorted(unknown))
            )
        if type(payload["version"]) is not int:
            raise ValueError("rules version must be an integer")

        def decimal_field(name: str) -> Decimal:
            value = payload[name]
            if isinstance(value, bool):
                raise ValueError(f"{name} must be numeric")
            try:
                result = Decimal(str(value))
            except (InvalidOperation, ValueError):
                raise ValueError(f"{name} must be numeric") from None
            if not result.is_finite() or result < ZERO:
                raise ValueError(f"{name} must be finite and nonnegative")
            return result

        rules = cls(
            version=int(payload["version"]),
            single_stock_active_limit=decimal_field("single_stock_active_limit"),
            industry_active_limit=decimal_field("industry_active_limit"),
            industry_chain_active_limit=decimal_field("industry_chain_active_limit"),
            profit_driver_active_limit=decimal_field("profit_driver_active_limit"),
            profit_driver_absolute_limit=decimal_field("profit_driver_absolute_limit"),
            cash_target_min=decimal_field("cash_target_min"),
            cash_red_min=decimal_field("cash_red_min"),
            stock_to_nav_red_max=decimal_field("stock_to_nav_red_max"),
        )
        if rules.cash_red_min > rules.cash_target_min:
            raise ValueError("cash_red_min cannot exceed cash_target_min")
        if rules.profit_driver_active_limit > rules.profit_driver_absolute_limit:
            raise ValueError(
                "profit_driver_active_limit cannot exceed profit_driver_absolute_limit"
            )
        declared = payload.get("rule_id")
        if declared is not None and declared != rules.rule_id:
            raise ValueError(
                f"rule_id/content mismatch: declared={declared}; computed={rules.rule_id}"
            )
        return rules

    def payload(self) -> dict[str, int | str]:
        return {
            "version": self.version,
            "single_stock_active_limit": str(self.single_stock_active_limit),
            "industry_active_limit": str(self.industry_active_limit),
            "industry_chain_active_limit": str(self.industry_chain_active_limit),
            "profit_driver_active_limit": str(self.profit_driver_active_limit),
            "profit_driver_absolute_limit": str(self.profit_driver_absolute_limit),
            "cash_target_min": str(self.cash_target_min),
            "cash_red_min": str(self.cash_red_min),
            "stock_to_nav_red_max": str(self.stock_to_nav_red_max),
        }

    @property
    def content_sha256(self) -> str:
        canonical = json.dumps(
            self.payload(), ensure_ascii=True, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    @property
    def rule_id(self) -> str:
        return f"rules-v{self.version}-{self.content_sha256[:12]}"

    def to_dict(self) -> dict[str, int | str]:
        return {"rule_id": self.rule_id, **self.payload()}


@dataclass(frozen=True)
class InstrumentClassification:
    symbol: str
    stock_type: str | None
    framework_bucket: str | None
    industry: str | None
    industry_chain: str | None
    profit_driver: str | None
    verified: bool
    source: str

    @property
    def complete(self) -> bool:
        return self.verified and all(
            value not in (None, "")
            for value in (
                self.stock_type,
                self.framework_bucket,
                self.industry,
                self.industry_chain,
                self.profit_driver,
                self.source,
            )
        )


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    reason_codes: tuple[str, ...]
    net_asset_before: Decimal | None
    net_asset_after: Decimal | None
    proposed_weight: Decimal | None
    detail: Mapping[str, str]


@dataclass(frozen=True)
class PortfolioRiskSnapshot:
    status: str
    reason_codes: tuple[str, ...]
    net_asset: Decimal | None
    cash_ratio: Decimal | None
    stock_to_nav: Decimal | None
    single_stock_weights: Mapping[str, Decimal]
    group_weights: Mapping[str, Decimal]
    missing_prices: tuple[str, ...]
    unverified_classifications: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "reason_codes": list(self.reason_codes),
            "net_asset": None if self.net_asset is None else str(self.net_asset),
            "cash_ratio": None if self.cash_ratio is None else str(self.cash_ratio),
            "stock_to_nav": None if self.stock_to_nav is None else str(self.stock_to_nav),
            "single_stock_weights": {
                key: str(value) for key, value in self.single_stock_weights.items()
            },
            "group_weights": {
                key: str(value) for key, value in self.group_weights.items()
            },
            "missing_prices": list(self.missing_prices),
            "unverified_classifications": list(self.unverified_classifications),
        }


def load_rules(path: Path | str) -> Rules:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("rules payload must be an object")
    return Rules.from_payload(payload)


def _market_values(
    positions: Mapping[str, Position],
    prices: Mapping[str, Decimal],
) -> tuple[dict[str, Decimal], tuple[str, ...]]:
    values: dict[str, Decimal] = {}
    missing: list[str] = []
    for symbol, position in positions.items():
        price = prices.get(symbol)
        if price is None or not price.is_finite() or price <= ZERO:
            missing.append(symbol)
            continue
        values[symbol] = position.quantity * price
    return values, tuple(sorted(missing))


@dataclass(frozen=True)
class PortfolioMarks:
    values: Mapping[str, Decimal]
    missing_prices: tuple[str, ...]
    net_asset: Decimal | None
    weights: Mapping[str, Decimal]
    weight_status: str


def mark_portfolio(
    positions: Mapping[str, Position], prices: Mapping[str, Decimal], *,
    cash: Decimal | None, debt: Decimal | None,
) -> PortfolioMarks:
    """Mark observable holdings. Weights additionally require a complete, positive NAV."""
    values, missing = _market_values(positions, prices)
    if missing:
        return PortfolioMarks(values, missing, None, {}, "incomplete_prices")
    if cash is None or debt is None:
        return PortfolioMarks(values, (), None, {}, "unknown_balance")
    nav = cash + sum(values.values(), start=ZERO) - debt
    if nav <= ZERO:
        return PortfolioMarks(values, (), nav, {}, "nonpositive_nav")
    return PortfolioMarks(values, (), nav, {s: value / nav for s, value in values.items()}, "ok")


def _account_red_reasons(
    cash: Decimal,
    debt: Decimal,
    stock_value: Decimal,
    rules: Rules,
    suffix: str,
) -> list[str]:
    net_asset = cash + stock_value - debt
    if net_asset <= ZERO:
        return [f"nonpositive_nav_{suffix}"]
    reasons: list[str] = []
    if cash / net_asset < rules.cash_red_min:
        reasons.append(f"cash_red_{suffix}")
    if stock_value / net_asset > rules.stock_to_nav_red_max:
        reasons.append(f"stock_leverage_red_{suffix}")
    return reasons


def _group_exposure(
    market_values: Mapping[str, Decimal],
    classifications: Mapping[str, InstrumentClassification],
    field: str,
    target_value: str,
) -> Decimal:
    total = ZERO
    for symbol, value in market_values.items():
        item = classifications.get(symbol)
        if item is not None and getattr(item, field) == target_value:
            total += value
    return total


def evaluate_buy(
    state: PortfolioState,
    trade: TradeEvent,
    prices: Mapping[str, Decimal],
    classifications: Mapping[str, InstrumentClassification],
    rules: Rules,
    *,
    mode: str,
) -> RiskDecision:
    if mode not in {"red_gate", "full_rules"}:
        raise ValueError(f"unsupported risk mode: {mode}")
    if trade.business_type not in {"cash_buy", "financing_buy"}:
        raise ValueError("evaluate_buy only accepts buy trades")

    reasons: list[str] = []
    detail: dict[str, str] = {}
    current_values, missing_prices = _market_values(state.positions, prices)
    target_price = prices.get(trade.symbol, trade.price)
    if missing_prices or target_price <= ZERO:
        reasons.append("price_unverified")
        detail["missing_prices"] = ",".join(missing_prices)
        return RiskDecision(False, tuple(reasons), None, None, None, detail)

    current_stock_value = sum(current_values.values(), start=ZERO)
    nav_before = state.cash + current_stock_value - state.debt
    pretrade_red = _account_red_reasons(
        state.cash,
        state.debt,
        current_stock_value,
        rules,
        "pretrade",
    )
    if pretrade_red:
        reasons.append("account_red_pretrade")
        reasons.extend(pretrade_red)

    settled = abs(trade.settlement_amount)
    if settled == ZERO:
        settled = trade.quantity * trade.price + (trade.fee or ZERO)
    proposed_market_value = trade.quantity * target_price
    post_values = dict(current_values)
    post_values[trade.symbol] = post_values.get(trade.symbol, ZERO) + proposed_market_value
    post_stock_value = sum(post_values.values(), start=ZERO)
    post_cash = state.cash - settled if trade.business_type == "cash_buy" else state.cash
    post_debt = state.debt + settled if trade.business_type == "financing_buy" else state.debt
    nav_after = post_cash + post_stock_value - post_debt
    posttrade_red = _account_red_reasons(
        post_cash,
        post_debt,
        post_stock_value,
        rules,
        "posttrade",
    )
    if posttrade_red:
        reasons.append("account_red_posttrade")
        reasons.extend(posttrade_red)

    proposed_weight: Decimal | None = None
    if nav_after > ZERO:
        proposed_weight = post_values[trade.symbol] / nav_after
    if mode == "full_rules":
        target_class = classifications.get(trade.symbol)
        incomplete_symbols = [
            symbol
            for symbol in post_values
            if symbol not in classifications or not classifications[symbol].complete
        ]
        if target_class is None or not target_class.complete or incomplete_symbols:
            reasons.append("classification_unverified")
            detail["unverified_classifications"] = ",".join(sorted(incomplete_symbols))
        if nav_after > ZERO:
            if post_cash / nav_after < rules.cash_target_min:
                reasons.append("cash_target_breach")
            if proposed_weight is not None and proposed_weight > rules.single_stock_active_limit:
                reasons.append("single_stock_limit")
            if target_class is not None and target_class.complete:
                group_specs = (
                    ("industry", target_class.industry, rules.industry_active_limit, "industry_limit"),
                    (
                        "industry_chain",
                        target_class.industry_chain,
                        rules.industry_chain_active_limit,
                        "industry_chain_limit",
                    ),
                    (
                        "profit_driver",
                        target_class.profit_driver,
                        rules.profit_driver_active_limit,
                        "profit_driver_limit",
                    ),
                )
                for field, value, limit, reason in group_specs:
                    assert value is not None
                    exposure = _group_exposure(post_values, classifications, field, value)
                    weight = exposure / nav_after
                    detail[f"{field}_weight"] = str(weight)
                    if weight > limit:
                        reasons.append(reason)
                    if (
                        field == "profit_driver"
                        and weight > rules.profit_driver_absolute_limit
                    ):
                        reasons.append("profit_driver_absolute_limit")

    deduplicated = tuple(dict.fromkeys(reasons))
    return RiskDecision(
        allowed=not deduplicated,
        reason_codes=deduplicated,
        net_asset_before=nav_before,
        net_asset_after=nav_after,
        proposed_weight=proposed_weight,
        detail=detail,
    )


def evaluate_portfolio(
    state: PortfolioState,
    prices: Mapping[str, Decimal],
    classifications: Mapping[str, InstrumentClassification],
    rules: Rules,
) -> PortfolioRiskSnapshot:
    reasons: list[str] = []
    marks = mark_portfolio(state.positions, prices, cash=state.cash, debt=state.debt)
    market_values, missing_prices = marks.values, marks.missing_prices
    unverified = tuple(
        sorted(
            symbol
            for symbol in state.positions
            if symbol not in classifications or not classifications[symbol].complete
        )
    )
    if missing_prices:
        reasons.append("price_unverified")
    if unverified:
        reasons.append("classification_unverified")
    if missing_prices:
        return PortfolioRiskSnapshot(
            status="yellow",
            reason_codes=tuple(reasons),
            net_asset=None,
            cash_ratio=None,
            stock_to_nav=None,
            single_stock_weights={},
            group_weights={},
            missing_prices=missing_prices,
            unverified_classifications=unverified,
        )

    market_value = sum(market_values.values(), start=ZERO)
    net_asset = marks.net_asset
    assert net_asset is not None  # all holdings have usable quotes and account totals
    if net_asset <= ZERO:
        reasons.append("nonpositive_nav")
        return PortfolioRiskSnapshot(
            status="red",
            reason_codes=tuple(reasons),
            net_asset=net_asset,
            cash_ratio=None,
            stock_to_nav=None,
            single_stock_weights={},
            group_weights={},
            missing_prices=missing_prices,
            unverified_classifications=unverified,
        )

    cash_ratio = state.cash / net_asset
    stock_to_nav = market_value / net_asset
    red = False
    yellow = bool(unverified)
    if cash_ratio < rules.cash_red_min:
        reasons.append("cash_red")
        red = True
    elif cash_ratio < rules.cash_target_min:
        reasons.append("cash_below_target")
        yellow = True
    if stock_to_nav > rules.stock_to_nav_red_max:
        reasons.append("stock_leverage_red")
        red = True

    single_weights = marks.weights
    if any(weight > rules.single_stock_active_limit for weight in single_weights.values()):
        reasons.append("single_stock_limit")
        red = True

    group_totals: dict[str, Decimal] = {}
    for symbol, value in market_values.items():
        item = classifications.get(symbol)
        if item is None or not item.complete:
            continue
        for prefix, group in (
            ("industry", item.industry),
            ("industry_chain", item.industry_chain),
            ("profit_driver", item.profit_driver),
        ):
            assert group is not None
            key = f"{prefix}:{group}"
            group_totals[key] = group_totals.get(key, ZERO) + value
    group_weights = {key: value / net_asset for key, value in group_totals.items()}
    if any(
        key.startswith("industry:") and value > rules.industry_active_limit
        for key, value in group_weights.items()
    ):
        reasons.append("industry_limit")
        red = True
    if any(
        key.startswith("industry_chain:")
        and value > rules.industry_chain_active_limit
        for key, value in group_weights.items()
    ):
        reasons.append("industry_chain_limit")
        red = True
    if any(
        key.startswith("profit_driver:")
        and value > rules.profit_driver_active_limit
        for key, value in group_weights.items()
    ):
        reasons.append("profit_driver_limit")
        red = True
    if any(
        key.startswith("profit_driver:")
        and value > rules.profit_driver_absolute_limit
        for key, value in group_weights.items()
    ):
        reasons.append("profit_driver_absolute_limit")
        red = True

    status = "red" if red else "yellow" if yellow else "green"
    return PortfolioRiskSnapshot(
        status=status,
        reason_codes=tuple(dict.fromkeys(reasons)),
        net_asset=net_asset,
        cash_ratio=cash_ratio,
        stock_to_nav=stock_to_nav,
        single_stock_weights=single_weights,
        group_weights=group_weights,
        missing_prices=missing_prices,
        unverified_classifications=unverified,
    )
