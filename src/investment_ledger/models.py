from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from types import MappingProxyType
from typing import Mapping


ZERO = Decimal("0")


@dataclass(frozen=True)
class TradeEvent:
    trade_id: str
    traded_at: str
    trade_date: str
    symbol: str
    name: str
    business_type: str
    quantity: Decimal
    price: Decimal
    settlement_amount: Decimal
    fee: Decimal | None
    financing: bool


@dataclass(frozen=True)
class Lot:
    acquired_date: str
    quantity: Decimal


@dataclass(frozen=True)
class Position:
    symbol: str
    name: str
    quantity: Decimal
    average_cost: Decimal
    lots: tuple[Lot, ...] = ()


@dataclass(frozen=True)
class PortfolioState:
    cash: Decimal
    debt: Decimal = ZERO
    positions: Mapping[str, Position] = field(
        default_factory=lambda: MappingProxyType({})
    )
    as_of_date: str | None = None

    @classmethod
    def empty(
        cls,
        cash: Decimal,
        debt: Decimal = ZERO,
        as_of_date: str | None = None,
    ) -> "PortfolioState":
        return cls(
            cash=cash,
            debt=debt,
            positions=MappingProxyType({}),
            as_of_date=as_of_date,
        )


@dataclass(frozen=True)
class ExecutionResult:
    state: PortfolioState
    decision: str
    executed_quantity: Decimal
    reason_code: str
    detail: str = ""

