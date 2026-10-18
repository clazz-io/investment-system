from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from .models import PortfolioState


TRACKS = ("actual", "filtered", "shadow", "hold")


@dataclass(frozen=True)
class PriceBar:
    symbol: str
    trade_date: str
    open: Decimal | None
    high: Decimal
    low: Decimal
    close: Decimal
    previous_close: Decimal | None
    volume: Decimal | None


@dataclass(frozen=True)
class CostModel:
    commission_rate: Decimal
    minimum_commission: Decimal
    stamp_duty_rate: Decimal
    slippage_bps: Decimal
    financing_daily_rate: Decimal | None
    main_board_limit_pct: Decimal
    growth_board_limit_pct: Decimal
    beijing_limit_pct: Decimal
    attribution_tolerance_cny: Decimal = Decimal("1.00")


@dataclass(frozen=True)
class SimExecution:
    state: PortfolioState
    status: str
    requested_quantity: Decimal
    filled_quantity: Decimal
    fill_price: Decimal | None
    gross_amount: Decimal
    commission: Decimal
    stamp_duty: Decimal
    fees: Decimal
    slippage: Decimal
    reason_codes: tuple[str, ...]


@dataclass(frozen=True)
class DecisionOrder:
    decision_id: str
    batch_id: str
    track: str
    sequence_no: int
    symbol: str
    action: str
    trade_type: str
    permission: str
    target_weight: Decimal | None
    max_weight: Decimal | None
    risk_budget_r: Decimal | None
    stress_stop_price: Decimal | None
    max_open_gap_pct: Decimal | None
    logic_invalidation: str | None
    valid_from: str
    valid_until: str
    reason_codes: tuple[str, ...]
    evidence_snapshot_ids: tuple[str, ...]
    verification_status: str


@dataclass(frozen=True)
class DecisionFreezeResult:
    batch_id: str
    status: str
    verification_status: str
    orders: tuple[DecisionOrder, ...]
    duplicate: bool
