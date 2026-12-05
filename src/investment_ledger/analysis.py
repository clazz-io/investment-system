"""Decision-support domain layer (P0): sector state machine + evidence cards.

Implements framework/Investment-System/decision/regime-triggers.md faithfully:
five-dimension 0/1/2 scoring, the six mutually exclusive states, the single
decision order, anti-bounce degradation and the key-data verification gate.
Missing data is a state — it never triggers retreat, only blocks confirmation
of main_uptrend / reversal_confirmed."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Mapping, Sequence

from .app.calendar import latest_completed_daily_bar_date, register_utc_clock, utc_instant
from .cockpit_history import end_of_day
from .db import import_transaction
from .decisions import record_evidence_snapshot
from .ids import sha256_bytes, stable_id

SECTOR_STATE_MODEL_VERSION = "sector-state-v1"

SECTOR_STATES = (
    "main_uptrend",
    "high_divergence",
    "retreat_confirmed",
    "bottom_watch",
    "reversal_trial",
    "reversal_confirmed",
)

STATE_LABELS = {
    "main_uptrend": "主升",
    "high_divergence": "高位分歧",
    "retreat_confirmed": "退潮确认",
    "bottom_watch": "底部观察",
    "reversal_trial": "反转试错",
    "reversal_confirmed": "反转确认",
}

DEFAULT_PERMISSIONS = {
    "main_uptrend": "持有；服从闸口与上限后可分批增加",
    "high_divergence": "停止追高；只管理机动仓",
    "retreat_confirmed": "减弱票/补涨/主题/机动仓；核心仓按持仓卡处理",
    "bottom_watch": "只研究，不建观察底仓",
    "reversal_trial": "仅 0.20R；名义仓位上限 2%",
    "reversal_confirmed": "可按普通 0.40R 分批；不自动获得主线增强",
}

DIMENSIONS = (
    "relative_strength",
    "breadth",
    "leadership",
    "flows",
    "fundamentals",
)

# regime-triggers.md §四: every confirmation close of main_uptrend and
# reversal_confirmed must have ALL key inputs verified.
KEY_DIMENSIONS = DIMENSIONS

ASCENDING_STATES = frozenset({"main_uptrend", "high_divergence"})

MANUAL_FLAGS = ("logic_invalidated", "liquidity_squeeze", "structure_broken")


@dataclass(frozen=True)
class SectorScores:
    relative_strength: int | None
    breadth: int | None
    leadership: int | None
    flows: int | None
    fundamentals: int | None

    @property
    def total(self) -> int:
        return sum(
            value for value in self.dimension_scores().values() if value is not None
        )

    def dimension_scores(self) -> dict[str, int | None]:
        return {dim: getattr(self, dim) for dim in DIMENSIONS}

    def values(self) -> dict[str, int | None]:
        # kept for JSON serialization callers; alias of dimension_scores
        return self.dimension_scores()

    @property
    def missing(self) -> tuple[str, ...]:
        return tuple(dim for dim in DIMENSIONS if getattr(self, dim) is None)


@dataclass(frozen=True)
class SectorMachineInput:
    previous_state: str
    streaks: Mapping[str, int] = field(default_factory=dict)
    scores: SectorScores = None  # type: ignore[assignment]
    improved_dims_vs_5d: int | None = None
    logic_invalidated: bool = False
    liquidity_squeeze: bool = False
    structure_broken: bool = False
    breadth_at_last_main: int | None = None
    flows_at_last_main: int | None = None
    weekly_review: bool = False

    def __post_init__(self) -> None:
        if self.previous_state not in SECTOR_STATES:
            raise ValueError(f"unsupported previous_state: {self.previous_state}")
        if self.scores is None:
            raise ValueError("scores are required")


@dataclass(frozen=True)
class SectorStateResult:
    state: str
    consecutive_closes: int
    streaks: Mapping[str, int]
    reasons: tuple[str, ...]
    predicates: Mapping[str, bool]

    @property
    def state_label(self) -> str:
        return STATE_LABELS[self.state]

    @property
    def permission(self) -> str:
        return DEFAULT_PERMISSIONS[self.state]


def _main_predicates(scores: SectorScores) -> dict[str, bool]:
    return {
        "total_ge_8": scores.total >= 8,
        "relative_strength_is_2": scores.relative_strength == 2,
        "leadership_is_2": scores.leadership == 2,
        "fundamentals_ge_1": scores.fundamentals is not None and scores.fundamentals >= 1,
        "key_data_complete": not scores.missing,
    }


def _trial_predicates(scores: SectorScores, improved: int | None) -> dict[str, bool]:
    return {
        "relative_strength_positive": scores.relative_strength is not None and scores.relative_strength > 0,
        "breadth_positive": scores.breadth is not None and scores.breadth > 0,
        "leadership_positive": scores.leadership is not None and scores.leadership > 0,
        "total_ge_6": scores.total >= 6,
        "three_dims_improved_vs_5d": improved is not None and improved >= 3,
    }


def _next_streaks(streaks: Mapping[str, int]) -> dict[str, int]:
    return {key: int(value) for key, value in streaks.items()}


def next_sector_state(inp: SectorMachineInput) -> SectorStateResult:
    """The single decision order of regime-triggers.md §四. One close, one
    state; earlier branches win; missing data blocks confirmation but never
    triggers retreat by itself."""
    scores = inp.scores
    streaks = _next_streaks(inp.streaks)
    streaks.setdefault("main", 0)
    streaks.setdefault("low_total", 0)
    streaks.setdefault("divergence", 0)
    streaks.setdefault("reversal_trial", 0)
    streaks.setdefault("reversal_confirmed", 0)

    immediate_risk = (
        inp.logic_invalidated
        or inp.liquidity_squeeze
        or inp.structure_broken
        or (scores.relative_strength == 0 and scores.leadership == 0)
    )
    risk_reasons = tuple(
        flag for flag, on in (
            ("logic_invalidated", inp.logic_invalidated),
            ("liquidity_squeeze", inp.liquidity_squeeze),
            ("structure_broken", inp.structure_broken),
        ) if on
    ) + (
        ("relative_strength_and_leadership_zero",)
        if scores.relative_strength == 0 and scores.leadership == 0
        else ()
    )

    if inp.previous_state in ASCENDING_STATES:
        # 1. retreat first
        if immediate_risk:
            return SectorStateResult(
                "retreat_confirmed", 1, streaks,
                ("retreat_immediate",) + risk_reasons,
                {"immediate_risk": True},
            )
        # Missing data never triggers retreat (regime-triggers.md §四):
        # only verified weakness does, so the low-total counter runs on
        # complete scores only.
        if not scores.missing and scores.total <= 4:
            streaks["low_total"] = streaks.get("low_total", 0) + 1
            if streaks["low_total"] >= 2:
                return SectorStateResult(
                    "retreat_confirmed", streaks["low_total"], streaks,
                    ("retreat_low_total_two_closes",),
                    {"total": scores.total, "low_total_streak": streaks["low_total"]},
                )
        else:
            streaks["low_total"] = 0

        main = _main_predicates(scores)
        # 2. divergence can only re-enter main after 3 full closes
        if inp.previous_state == "high_divergence":
            if all(main.values()):
                streaks["main"] = streaks.get("main", 0) + 1
                if streaks["main"] >= 3:
                    return SectorStateResult(
                        "main_uptrend", streaks["main"], streaks,
                        ("main_reconfirmed_after_divergence",), main,
                    )
            else:
                streaks["main"] = 0
            streaks["divergence"] = streaks.get("divergence", 0) + 1
            return SectorStateResult(
                "high_divergence", streaks["divergence"], streaks,
                ("high_divergence_continues",), main,
            )

        # 3. main downgrade takes priority over raw main score
        downgrade_reasons: list[str] = []
        if not scores.missing and 5 <= scores.total <= 7:
            downgrade_reasons.append("total_between_5_and_7")
        for dim, previous in (
            ("breadth", inp.breadth_at_last_main),
            ("flows", inp.flows_at_last_main),
        ):
            today = getattr(scores, dim)
            if previous == 2 and today in (0, 1):
                downgrade_reasons.append(f"{dim}_downgraded_from_main")
        if downgrade_reasons:
            streaks["main"] = 0
            streaks["divergence"] = 1
            return SectorStateResult(
                "high_divergence", 1, streaks,
                tuple(downgrade_reasons), main,
            )

        # 4. main holds only while every predicate holds
        if all(main.values()):
            streaks["main"] = streaks.get("main", 0) + 1
            return SectorStateResult(
                "main_uptrend", streaks["main"], streaks, ("main_continues",), main,
            )
        streaks["main"] = 0
        streaks["divergence"] = 1
        failed = tuple(name for name, ok in main.items() if not ok)
        return SectorStateResult(
            "high_divergence", 1, streaks,
            ("main_predicate_failed",) + failed, main,
        )

    # 5. weak-recovery branch
    if immediate_risk:
        return SectorStateResult(
            "bottom_watch", 1, streaks,
            ("risk_back_to_bottom_watch",) + risk_reasons,
            {"immediate_risk": True},
        )
    main = _main_predicates(scores)
    confirmed = _main_predicates(scores)  # same predicate set per protocol
    trial = _trial_predicates(scores, inp.improved_dims_vs_5d)
    if inp.previous_state == "reversal_confirmed" and inp.weekly_review:
        # weekly-review promotion only, never intra-week
        if all(main.values()):
            streaks["main"] = streaks.get("main", 0) + 1
            if streaks["main"] >= 3:
                return SectorStateResult(
                    "main_uptrend", streaks["main"], streaks,
                    ("promoted_at_weekly_review",), main,
                )
        else:
            streaks["main"] = 0
    confirmed_ok = all(confirmed.values())
    trial_core_ok = (
        trial["relative_strength_positive"]
        and trial["breadth_positive"]
        and trial["leadership_positive"]
        and trial["total_ge_6"]
    )
    if confirmed_ok:
        streaks["reversal_confirmed"] = streaks.get("reversal_confirmed", 0) + 1
        if streaks["reversal_confirmed"] >= 3:
            return SectorStateResult(
                "reversal_confirmed", streaks["reversal_confirmed"], streaks,
                ("reversal_confirmed_streak",), confirmed,
            )
    else:
        streaks["reversal_confirmed"] = 0
    # While the confirmed streak builds (1-2 closes) a sector already in
    # reversal_trial stays there instead of collapsing to bottom_watch.
    continues_trial = confirmed_ok and trial_core_ok and inp.previous_state in {
        "reversal_trial", "reversal_confirmed",
    }
    if all(trial.values()) or continues_trial:
        streaks["reversal_trial"] = streaks.get("reversal_trial", 0) + 1
        if streaks["reversal_trial"] >= 2 or continues_trial:
            return SectorStateResult(
                "reversal_trial", streaks["reversal_trial"], streaks,
                ("reversal_trial_streak",), trial,
            )
    else:
        streaks["reversal_trial"] = 0
    return SectorStateResult(
        "bottom_watch", 1, streaks, ("bottom_watch_default",),
        {**trial, **confirmed},
    )


# ---------------------------------------------------------------------------
# Five-dimension scoring from market data (fundamentals are manual input).
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SeriesView:
    closes: tuple[tuple[str, Decimal], ...]  # (trade_date, close) ascending

    def return_over(self, bars: int) -> Decimal | None:
        if len(self.closes) <= bars:
            return None
        latest = self.closes[-1][1]
        base = self.closes[-1 - bars][1]
        if base == 0:
            return None
        return latest / base - Decimal("1")

    def prev_return_over(self, bars: int) -> Decimal | None:
        if len(self.closes) <= bars + 1:
            return None
        latest = self.closes[-2][1]
        base = self.closes[-2 - bars][1]
        if base == 0:
            return None
        return latest / base - Decimal("1")

    def ma(self, bars: int) -> Decimal | None:
        if len(self.closes) < bars:
            return None
        window = self.closes[-bars:]
        return sum((close for _, close in window), start=Decimal("0")) / Decimal(bars)

    def at_high(self, bars: int) -> bool | None:
        if len(self.closes) < bars:
            return None
        window = [close for _, close in self.closes[-bars:]]
        return window[-1] == max(window)

    def at_low(self, bars: int) -> bool | None:
        if len(self.closes) < bars:
            return None
        window = [close for _, close in self.closes[-bars:]]
        return window[-1] == min(window)

    def volume_ratio(self, short: int, long: int) -> Decimal | None:
        return None  # volume scoring lives in _volume_score inputs


def _visible_bars(conn: sqlite3.Connection, symbol: str, as_of: str, cutoff: str,
                  limit: int, *, with_volume: bool = False) -> list[sqlite3.Row]:
    valid_volume = " AND volume IS NOT NULL" if with_volume else ""
    return conn.execute(
        "WITH visible AS (SELECT trade_date, close, volume, ROW_NUMBER() OVER ("
        "PARTITION BY trade_date ORDER BY CASE WHEN adjustment='qfq' THEN 0 ELSE 1 END, adjustment) AS rn "
        "FROM market_prices WHERE symbol=? AND trade_date<=? AND utc_instant(ingested_at)<=?) "
        f"SELECT trade_date,close,volume FROM visible WHERE rn=1{valid_volume} ORDER BY trade_date DESC LIMIT ?",
        (symbol, as_of, cutoff, limit),
    ).fetchall()


def _equal_weight_return(series_by_symbol: Mapping[str, tuple[tuple[str, Decimal], ...] | None], bars: int) -> tuple[Decimal | None, int, int]:
    returns = [
        SeriesView(closes=series).return_over(bars)
        for series in series_by_symbol.values()
        if series is not None
    ]
    valid = [value for value in returns if value is not None]
    universe = len(series_by_symbol)
    if not valid or universe == 0:
        return None, len(valid), universe
    return sum(valid, start=Decimal("0")) / Decimal(len(valid)), len(valid), universe


def score_relative_strength(sector: Mapping[str, object], benchmark: Mapping[str, object]) -> tuple[int | None, dict[str, object]]:
    r5, r20 = sector.get(5), sector.get(20)
    p5, p20 = benchmark.get(5), benchmark.get(20)
    if r5 is None or r20 is None or p5 is None or p20 is None:
        return None, {"sector_r5": _text(r5), "sector_r20": _text(r20),
                      "benchmark_r5": _text(p5), "benchmark_r20": _text(p20),
                      "missing": "return_history_insufficient"}
    rel5, rel20 = r5 - p5, r20 - p20
    prev_rel5 = None
    if sector.get("prev5") is not None and benchmark.get("prev5") is not None:
        prev_rel5 = sector["prev5"] - benchmark["prev5"]  # type: ignore[operator]
    prev_rel20 = None
    if sector.get("prev20") is not None and benchmark.get("prev20") is not None:
        prev_rel20 = sector["prev20"] - benchmark["prev20"]  # type: ignore[operator]
    improving = (prev_rel5 is not None and rel5 >= prev_rel5) or (
        prev_rel20 is not None and rel20 >= prev_rel20
    )
    if rel5 > 0 and rel20 > 0 and improving:
        score = 2
    elif rel5 > 0 or rel20 > 0:
        score = 1
    else:
        score = 0
    return score, {
        "rel_5d": _text(rel5), "rel_20d": _text(rel20),
        "prev_rel_5d": _text(prev_rel5), "prev_rel_20d": _text(prev_rel20),
    }


def _text(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def score_breadth(
    members: Sequence[tuple[str, tuple[tuple[str, Decimal], ...] | None]],
    prev_pct: Decimal | None,
) -> tuple[int | None, dict[str, object]]:
    covered = [(symbol, series) for symbol, series in members if series is not None and len(series) >= 21]
    universe = len(members)
    if universe == 0 or len(covered) < max(2, int(universe * 0.7)):
        return None, {"covered": len(covered), "universe": universe,
                      "missing": "member_price_coverage_insufficient"}
    above = 0
    new_highs = 0
    new_lows = 0
    for symbol, series in covered:
        ma20 = SeriesView(closes=series).ma(20)
        if ma20 is not None and series[-1][1] >= ma20:
            above += 1
        if SeriesView(closes=series).at_high(20):
            new_highs += 1
        if SeriesView(closes=series).at_low(20):
            new_lows += 1
    pct = Decimal(above) / Decimal(len(covered))
    if pct >= Decimal("0.6") and (prev_pct is None or pct >= prev_pct) and new_highs > new_lows:
        score = 2
    elif pct >= Decimal("0.4"):
        score = 1
    else:
        score = 0
    return score, {
        "above_ma20_pct": _text(pct), "prev_pct": _text(prev_pct),
        "new_highs_20d": new_highs, "new_lows_20d": new_lows,
        "covered": len(covered), "universe": universe,
    }


def score_leadership(
    members: Sequence[tuple[str, tuple[tuple[str, Decimal], ...] | None]],
    benchmark_r20: Decimal | None,
) -> tuple[int | None, dict[str, object]]:
    covered = [(symbol, series) for symbol, series in members if series is not None and len(series) >= 21]
    if len(covered) < 2 or benchmark_r20 is None:
        return None, {"covered": len(covered), "missing": "leaders_universe_insufficient"}
    ranked = sorted(
        ((symbol, SeriesView(closes=series).return_over(20), SeriesView(closes=series).ma(20))
         for symbol, series in covered),
        key=lambda item: (item[1] is None, item[1] if item[1] is not None else Decimal("0")),
        reverse=True,
    )
    top = [item for item in ranked[:3] if item[1] is not None]
    if not top:
        return None, {"missing": "leader_return_history_insufficient"}
    qualifying = sum(
        1 for _, ret, ma20 in top if ret > benchmark_r20 and ma20 is not None
    )
    mean_return = sum((ret for _, ret, _ in top), start=Decimal("0")) / Decimal(len(top))
    if qualifying >= 2:
        score = 2
    elif qualifying >= 1 or mean_return >= 0:
        score = 1
    else:
        score = 0
    return score, {
        "top_members": [symbol for symbol, _, _ in top],
        "qualifying_vs_benchmark": qualifying,
        "top_mean_20d": _text(mean_return),
    }


def _score_cutoff(conn: sqlite3.Connection, as_of: str, known_at: str | None) -> str:
    day = date.fromisoformat(as_of)
    cutoff = utc_instant(known_at or end_of_day(day).isoformat())
    if cutoff is None:
        raise ValueError("sector score cutoff requires a timezone")
    if day > latest_completed_daily_bar_date(conn, datetime.fromisoformat(cutoff)):
        raise ValueError("sector close is unavailable at the requested cutoff")
    register_utc_clock(conn)
    return cutoff


def score_flows(
    conn: sqlite3.Connection, symbols: Sequence[str], as_of: str,
    sector_r5: Decimal | None, *, known_at: str | None = None,
) -> tuple[int | None, dict[str, object]]:
    cutoff = _score_cutoff(conn, as_of, known_at)
    ratios: list[Decimal] = []
    for symbol in symbols:
        bars = _visible_bars(conn, symbol, as_of, cutoff, 20, with_volume=True)
        if len(bars) < 20:
            continue
        try:
            volumes = [Decimal(row["volume"]) for row in bars]
        except InvalidOperation:
            continue
        short = sum(volumes[:5]) / Decimal(5)
        long = sum(volumes) / Decimal(20)
        if long > 0:
            ratios.append(short / long)
    volume_available = len(ratios)
    if not ratios or volume_available < max(1, int(len(symbols) * 0.5)) or sector_r5 is None:
        return None, {"volume_covered": volume_available, "universe": len(symbols),
                      "missing": "volume_data_insufficient"}
    ratio = sum(ratios, start=Decimal("0")) / Decimal(len(ratios))
    note = "volume_proxy_no_etf_flow_data"
    if ratio >= Decimal("1.05") and sector_r5 > 0:
        # 2 would need ETF share data; without it we cap at 1 and say so.
        score = 1
    elif (ratio < Decimal("0.9") and sector_r5 < 0) or (ratio >= Decimal("1.1") and sector_r5 <= Decimal("-0.03")):
        score = 0
    else:
        score = 1
    return score, {
        "volume_ratio_5v20": _text(ratio), "sector_r5": _text(sector_r5),
        "note": note,
    }


def compute_sector_scores(
    conn: sqlite3.Connection,
    *,
    sector_id: str,
    benchmark_id: str,
    as_of: str,
    fundamentals: int | None,
    known_at: str | None = None,
) -> tuple[SectorScores, dict[str, object], tuple[str, ...]]:
    """Compute the five dimension scores from market_prices; fundamentals are
    manual input (None = unverified, never silently 1)."""
    cutoff = _score_cutoff(conn, as_of, known_at)

    def members_of(parent_id: str) -> dict[str, list[sqlite3.Row]]:
        rows = conn.execute(
            "SELECT symbol FROM analysis_sector_members WHERE sector_id = ? "
            "AND valid_from <= ? AND (valid_to IS NULL OR valid_to >= ?)",
            (parent_id, as_of, as_of),
        ).fetchall()
        return {
            row["symbol"]: _visible_bars(conn, row["symbol"], as_of, cutoff, 60)
            for row in rows
        }

    def closes(members):
        return {symbol: tuple((row["trade_date"], Decimal(row["close"])) for row in reversed(bars))
                for symbol, bars in members.items()}

    sector_bars = members_of(sector_id)
    sector_series = closes(sector_bars)
    benchmark_series = closes(members_of(benchmark_id))
    if not sector_series:
        raise ValueError(f"sector {sector_id} has no members valid at {as_of}")
    if not benchmark_series:
        raise ValueError(f"benchmark {benchmark_id} has no members valid at {as_of}")

    sr5, cov5, uni5 = _equal_weight_return(sector_series, 5)
    sr20, cov20, uni20 = _equal_weight_return(sector_series, 20)
    br5, _, _ = _equal_weight_return(benchmark_series, 5)
    br20, _, _ = _equal_weight_return(benchmark_series, 20)
    sp5 = _prev_ew(sector_series, 5)
    sp20 = _prev_ew(sector_series, 20)
    bp5 = _prev_ew(benchmark_series, 5)
    bp20 = _prev_ew(benchmark_series, 20)

    rs_score, rs_evidence = score_relative_strength(
        {5: sr5, 20: sr20, "prev5": sp5, "prev20": sp20},
        {5: br5, 20: br20, "prev5": bp5, "prev20": bp20},
    )
    member_items = sorted(sector_series.items())
    prev_pct = None
    prior = _state_history(conn, sector_id, as_of, cutoff, 1)
    prev_row = prior[0] if prior else None
    if prev_row is not None:
        try:
            prev_pct_raw = json.loads(prev_row["evidence_json"]).get("breadth", {}).get("above_ma20_pct")
            if prev_pct_raw is not None:
                prev_pct = Decimal(str(prev_pct_raw))
        except (json.JSONDecodeError, InvalidOperation, KeyError):
            prev_pct = None
    breadth_score, breadth_evidence = score_breadth(member_items, prev_pct)
    leadership_score, leadership_evidence = score_leadership(member_items, br20)
    flows_score, flows_evidence = score_flows(conn, sorted(sector_bars), as_of, sr5, known_at=cutoff)

    missing_notes: list[str] = []
    if fundamentals is None:
        missing_notes.append("fundamentals_manual_input_missing")
    evidence = {
        "relative_strength": rs_evidence,
        "breadth": breadth_evidence,
        "leadership": leadership_evidence,
        "flows": flows_evidence,
        "fundamentals": {"score": fundamentals, "source": "manual"},
        "benchmark_id": benchmark_id,
        "return_coverage": {"bars5": f"{cov5}/{uni5}", "bars20": f"{cov20}/{uni20}"},
    }
    scores = SectorScores(
        relative_strength=rs_score,
        breadth=breadth_score,
        leadership=leadership_score,
        flows=flows_score,
        fundamentals=fundamentals,
    )
    return scores, evidence, tuple(missing_notes)


def _prev_ew(series_by_symbol: Mapping[str, tuple[tuple[str, Decimal], ...] | None], bars: int) -> Decimal | None:
    returns = [
        SeriesView(closes=series).prev_return_over(bars)
        for series in series_by_symbol.values()
        if series is not None
    ]
    valid = [value for value in returns if value is not None]
    if not valid:
        return None
    return sum(valid, start=Decimal("0")) / Decimal(len(valid))


# ---------------------------------------------------------------------------
# Persistence: sector registry, daily analysis run, falsifiable calls.
# ---------------------------------------------------------------------------

def register_sectors(
    conn: sqlite3.Connection,
    *,
    sectors: Sequence[Mapping[str, object]],
    members: Sequence[Mapping[str, object]],
    taxonomy_version: str,
    source: str,
    valid_from: str,
    manage_transaction: bool = True,
) -> tuple[int, int]:
    if not source.strip():
        raise ValueError("source must be a nonempty string")
    with import_transaction(conn, manage_transaction=manage_transaction):
        for item in sectors:
            sector_id = str(item.get("sector_id") or "").strip()
            name = str(item.get("name") or "").strip()
            if not sector_id or not name:
                raise ValueError("sector rows need sector_id and name")
            benchmark = item.get("benchmark_id")
            conn.execute(
                "INSERT INTO analysis_sectors(sector_id, name, parent_id, taxonomy_version, "
                "benchmark_id, description, status) VALUES(?, ?, ?, ?, ?, ?, 'active') "
                "ON CONFLICT(sector_id) DO UPDATE SET name = excluded.name, "
                "parent_id = excluded.parent_id, taxonomy_version = excluded.taxonomy_version, "
                "benchmark_id = COALESCE(excluded.benchmark_id, analysis_sectors.benchmark_id), "
                "description = excluded.description",
                (sector_id, name, item.get("parent_id"), taxonomy_version,
                 None if benchmark is None else str(benchmark), item.get("description")),
            )
        for item in members:
            sector_id = str(item.get("sector_id") or "").strip()
            symbol = str(item.get("symbol") or "").strip().zfill(6)
            if not sector_id or not symbol.isdigit():
                raise ValueError("member rows need sector_id and a numeric symbol")
            exchange = "SSE" if symbol.startswith(("5", "6", "9")) else "SZSE" if symbol.startswith(("0", "1", "2", "3")) else "BSE" if symbol.startswith(("4", "8")) else "UNKNOWN"
            conn.execute(
                "INSERT INTO instruments(symbol, exchange, name, asset_type) "
                "VALUES(?, ?, ?, 'equity') ON CONFLICT(symbol) DO NOTHING",
                (symbol, exchange, str(item.get("name") or symbol)),
            )
            weight = item.get("weight")
            conn.execute(
                "INSERT INTO analysis_sector_members(sector_id, symbol, valid_from, valid_to, "
                "weight, source) VALUES(?, ?, ?, NULL, ?, ?) "
                "ON CONFLICT(sector_id, symbol, valid_from) DO UPDATE SET "
                "weight = excluded.weight, source = excluded.source",
                (sector_id, symbol, valid_from,
                 None if weight in (None, "") else str(weight), source),
            )
    return len(sectors), len(members)


@dataclass(frozen=True)
class SectorAnalysisOutcome:
    sector_id: str
    state: str
    previous_state: str
    consecutive_closes: int
    scores: SectorScores
    run_id: str
    missing: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "sector_id": self.sector_id,
            "state": self.state,
            "state_label": STATE_LABELS[self.state],
            "previous_state": self.previous_state,
            "consecutive_closes": self.consecutive_closes,
            "scores": self.scores.values(),
            "total": self.scores.total,
            "missing": list(self.missing),
            "run_id": self.run_id,
        }


def _state_history(
    conn: sqlite3.Connection, sector_id: str, as_of: str, cutoff: str, limit: int,
    *, same_day: bool = False,
) -> list[sqlite3.Row]:
    operator = "=" if same_day else "<"
    return conn.execute(
        "WITH versions AS (SELECT * FROM analysis_sector_states UNION ALL "
        "SELECT * FROM analysis_sector_state_history), visible AS (SELECT *, ROW_NUMBER() OVER ("
        "PARTITION BY as_of ORDER BY utc_instant(known_at) DESC) AS rn FROM versions "
        f"WHERE sector_id=? AND as_of {operator} ? AND utc_instant(known_at)<=?) "
        "SELECT * FROM visible WHERE rn=1 ORDER BY as_of DESC LIMIT ?",
        (sector_id, as_of, cutoff, limit),
    ).fetchall()


def _improved_dims(current: SectorScores, history: Sequence[sqlite3.Row]) -> int | None:
    # five trading rows back, counting only strictly earlier closes
    if len(history) < 5:
        return None
    target = history[4]
    try:
        old = json.loads(target["scores_json"])
    except json.JSONDecodeError:
        return None
    improved = 0
    for dim in DIMENSIONS:
        old_value = old.get(dim)
        new_value = getattr(current, dim)
        if old_value is None or new_value is None:
            continue
        if new_value > int(old_value):
            improved += 1
    return improved


def analyze_sector(
    conn: sqlite3.Connection,
    *,
    sector_id: str,
    as_of: str,
    known_at: str,
    fundamentals: int | None = None,
    manual: Mapping[str, bool] | None = None,
    weekly_review: bool = False,
) -> SectorAnalysisOutcome:
    """Run the state machine for one sector at one close and persist the state,
    the inference run and the decision evidence."""
    with conn:
        # Serialize the history read, retry check and publication of this close.
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        sector = conn.execute(
            "SELECT sector_id, benchmark_id, status FROM analysis_sectors WHERE sector_id = ?",
            (sector_id,),
        ).fetchone()
        if sector is None:
            raise ValueError(f"unknown sector: {sector_id}")
        if sector["status"] != "active":
            raise ValueError(f"sector {sector_id} is not active")
        benchmark_id = sector["benchmark_id"]
        if not benchmark_id:
            raise ValueError(f"sector {sector_id} has no fixed benchmark")
        cutoff = utc_instant(known_at)
        if cutoff is None:
            raise ValueError("sector analysis cutoff requires a timezone")
        register_utc_clock(conn)
        history = _state_history(conn, sector_id, as_of, cutoff, 8)
        previous = history[0] if history else None
        newest = conn.execute(
            "SELECT * FROM analysis_sector_states WHERE sector_id = ? AND as_of = ?",
            (sector_id, as_of),
        ).fetchone()
        visible = _state_history(conn, sector_id, as_of, cutoff, 1, same_day=True)
        current = visible[0] if visible else None
        for row in (previous, current):
            if row is not None and row["benchmark_id"] != benchmark_id:
                raise ValueError(
                    f"benchmark changed for {sector_id}: {row['benchmark_id']} -> {benchmark_id}; "
                    "a new evidence card with a fresh history is required"
                )
        if fundamentals is not None and fundamentals not in (0, 1, 2):
            raise ValueError("fundamentals score must be 0, 1 or 2")
        scores, evidence, missing_notes = compute_sector_scores(
            conn, sector_id=sector_id, benchmark_id=benchmark_id,
            as_of=as_of, fundamentals=fundamentals, known_at=known_at,
        )
        manual = dict(manual or {})
        previous_state = "bottom_watch" if previous is None else previous["state"]
        streaks = {} if previous is None else json.loads(previous["streaks_json"])
        last_main = None
        for row in history:
            if row["state"] == "main_uptrend":
                last_main = row
                break
        breadth_at_last_main = None if last_main is None else json.loads(last_main["scores_json"]).get("breadth")
        flows_at_last_main = None if last_main is None else json.loads(last_main["scores_json"]).get("flows")
        improved_dims = _improved_dims(scores, history)
        machine = next_sector_state(SectorMachineInput(
            previous_state=previous_state,
            streaks=streaks,
            scores=scores,
            improved_dims_vs_5d=improved_dims,
            logic_invalidated=bool(manual.get("logic_invalidated", False)),
            liquidity_squeeze=bool(manual.get("liquidity_squeeze", False)),
            structure_broken=bool(manual.get("structure_broken", False)),
            breadth_at_last_main=breadth_at_last_main,
            flows_at_last_main=flows_at_last_main,
            weekly_review=weekly_review,
        ))
        base_inputs = {
            "sector_id": sector_id, "as_of": as_of, "benchmark_id": benchmark_id,
            "scores": scores.values(), "manual": manual,
            "weekly_review": weekly_review,
            "previous_state": previous_state,
        }
        inputs_json = json.dumps({
            **base_inputs, "model_version": SECTOR_STATE_MODEL_VERSION,
            "previous_streaks": streaks, "improved_dims_vs_5d": improved_dims,
            "breadth_at_last_main": breadth_at_last_main, "flows_at_last_main": flows_at_last_main,
            "score_evidence": evidence,
        }, sort_keys=True, default=str)
        inputs_hash = sha256_bytes(inputs_json.encode("utf-8"))
        missing = tuple(dict.fromkeys((*missing_notes, *scores.missing)))
        evidence = {
            **evidence,
            "reasons": list(machine.reasons),
            "predicates": dict(machine.predicates),
            "manual_flags": {flag: bool(manual.get(flag, False)) for flag in MANUAL_FLAGS},
            "permission": machine.permission,
        }
        streaks_json = json.dumps(machine.streaks, sort_keys=True)
        evidence_json = json.dumps(evidence, sort_keys=True, default=str)
        # Older run IDs omitted history and score evidence. Keep their original
        # timestamp and ID only if the stored assessment still agrees in full.
        if (current is not None and current["inputs_hash"] != inputs_hash
                and current["model_version"] == SECTOR_STATE_MODEL_VERSION
                and current["state"] == machine.state
                and current["consecutive_closes"] == machine.consecutive_closes
                and current["streaks_json"] == streaks_json
                and current["evidence_json"] == evidence_json):
            legacy_hash = sha256_bytes(json.dumps(base_inputs, sort_keys=True, default=str).encode("utf-8"))
            if current["inputs_hash"] == legacy_hash:
                inputs_hash = legacy_hash
        matching = current is not None and current["inputs_hash"] == inputs_hash
        receipt_time = utc_instant(current["known_at"]) if matching else cutoff
        original_id = stable_id("inference", sector_id, as_of, inputs_hash)
        legacy_run = conn.execute("SELECT known_at FROM analysis_inference_runs WHERE run_id=?", (original_id,)).fetchone()
        run_id = (original_id if legacy_run is not None and utc_instant(legacy_run[0]) == receipt_time
                  else stable_id("inference", sector_id, as_of, inputs_hash, receipt_time))
        outcome = SectorAnalysisOutcome(
            sector_id=sector_id, state=machine.state, previous_state=previous_state,
            consecutive_closes=machine.consecutive_closes, scores=scores, run_id=run_id, missing=missing,
        )
        if matching:
            return outcome
        if current is not None and utc_instant(current["known_at"]) == cutoff:
            raise ValueError("sector state already recorded with different inputs at this cutoff")
        # Late insertion of an earlier vintage must leave the latest materialization intact.
        archive_only = newest is not None and utc_instant(newest["known_at"]) > cutoff
        table = "analysis_sector_state_history" if archive_only else "analysis_sector_states"
        update = "" if archive_only else (
            "ON CONFLICT(sector_id, as_of) DO UPDATE SET state = excluded.state, "
            "previous_state = excluded.previous_state, consecutive_closes = excluded.consecutive_closes, "
            "scores_json = excluded.scores_json, streaks_json = excluded.streaks_json, "
            "evidence_json = excluded.evidence_json, missing_json = excluded.missing_json, "
            "inputs_hash = excluded.inputs_hash, known_at = excluded.known_at, "
            "model_version = excluded.model_version"
        )
        conn.execute(
            f"INSERT INTO {table}(sector_id, as_of, benchmark_id, previous_state, state, "
            "consecutive_closes, scores_json, streaks_json, evidence_json, missing_json, "
            "inputs_hash, model_version, known_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) " + update,
            (sector_id, as_of, benchmark_id, previous_state, machine.state,
             machine.consecutive_closes,
             json.dumps(scores.values(), sort_keys=True),
             streaks_json, evidence_json,
             json.dumps(list(missing), sort_keys=True),
             inputs_hash, SECTOR_STATE_MODEL_VERSION, known_at),
        )
        conn.execute(
            "INSERT INTO analysis_inference_runs(run_id, kind, as_of, known_at, model_version, "
            "weights_version, inputs_json, outputs_json, contributions_json, missing_json, "
            "confidence, created_at) VALUES(?, 'sector_state', ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(run_id) DO NOTHING",
            (run_id, as_of, known_at, SECTOR_STATE_MODEL_VERSION,
             inputs_json,
             json.dumps({"state": machine.state, "consecutive_closes": machine.consecutive_closes,
                         "reasons": list(machine.reasons)}, sort_keys=True),
             json.dumps({dim: (None if getattr(scores, dim) is None else getattr(scores, dim))
                         for dim in DIMENSIONS}, sort_keys=True),
             json.dumps(list(missing), sort_keys=True),
             None, known_at),
        )
        record_evidence_snapshot(
            conn,
            as_of_date=as_of,
            available_at=known_at,
            scope_type="sector",
            scope_id=sector_id,
            signal_type="sector_state",
            payload={
                "status": machine.state,
                "metrics": {
                    **{dim: getattr(scores, dim) for dim in DIMENSIONS if getattr(scores, dim) is not None},
                    "total": scores.total,
                },
                "missing_fields": list(missing),
            },
            verification_status="verified" if not scores.missing else "unverified",
            source=f"analysis:{SECTOR_STATE_MODEL_VERSION}",
        )
    return outcome


def analyze_all_sectors(
    conn: sqlite3.Connection,
    *,
    as_of: str,
    known_at: str,
    fundamentals: Mapping[str, int | None] | None = None,
    manual: Mapping[str, Mapping[str, bool]] | None = None,
    weekly_review: bool = False,
) -> dict[str, SectorAnalysisOutcome]:
    fundamentals = fundamentals or {}
    manual = manual or {}
    outcomes: dict[str, SectorAnalysisOutcome] = {}
    for row in conn.execute(
        "SELECT sector_id, benchmark_id FROM analysis_sectors WHERE status = 'active' "
        "ORDER BY sector_id"
    ).fetchall():
        sector_id = row["sector_id"]
        benchmark_id = row["benchmark_id"]
        # Pure benchmark definitions have no benchmark of their own; they are
        # inputs to other sectors' scoring, not analysis targets.
        if not benchmark_id or benchmark_id == sector_id:
            continue
        outcomes[sector_id] = analyze_sector(
            conn,
            sector_id=sector_id,
            as_of=as_of,
            known_at=known_at,
            fundamentals=fundamentals.get(sector_id),
            manual=manual.get(sector_id),
            weekly_review=weekly_review,
        )
    return outcomes


# --- Falsifiable call registry (design §3.7 / §7.1) ------------------------

CALL_DIRECTIONS = ("up", "down", "range", "neutral", "unknown")
CALL_CONFIDENCE = ("low", "medium", "high")
CALL_STATUSES = ("open", "hit", "miss", "void", "review")


def register_call(
    conn: sqlite3.Connection,
    *,
    subject_type: str,
    subject_id: str | None,
    claim: str,
    direction: str,
    horizon: str,
    confidence: str,
    invalidation: str,
    created_by: str,
    evidence: Mapping[str, object] | None = None,
    review_at: str | None = None,
    decision_impact: str | None = None,
    created_at: str,
) -> str:
    if not claim.strip() or not invalidation.strip():
        raise ValueError("call needs a falsifiable claim and invalidation condition")
    if direction not in CALL_DIRECTIONS:
        raise ValueError(f"unsupported direction: {direction}")
    if confidence not in CALL_CONFIDENCE:
        raise ValueError(f"unsupported confidence: {confidence}")
    if not horizon.strip():
        raise ValueError("horizon is required")
    call_id = stable_id("call", subject_type, subject_id, claim, direction, horizon, created_at)
    with conn:
        inserted = conn.execute(
            "INSERT INTO analysis_calls(call_id, subject_type, subject_id, claim, direction, "
            "horizon, confidence, evidence_json, invalidation, created_at, created_by, "
            "review_at, status, outcome_json, decision_impact) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', NULL, ?) "
            "ON CONFLICT(call_id) DO NOTHING",
            (call_id, subject_type, subject_id, claim, direction, horizon, confidence,
             json.dumps(evidence or {}, sort_keys=True), invalidation, created_at,
             created_by, review_at, decision_impact),
        )
        if inserted.rowcount:
            conn.execute(
                "INSERT INTO analysis_call_history(call_id,effective_at,status,review_at) VALUES(?,?,'open',?)",
                (call_id, created_at, review_at),
            )
    return call_id


def review_call(
    conn: sqlite3.Connection,
    *,
    call_id: str,
    status: str,
    reviewed_at: str,
    outcome: Mapping[str, object] | None = None,
    notes: str | None = None,
) -> None:
    if status not in CALL_STATUSES:
        raise ValueError(f"unsupported call status: {status}")
    row = conn.execute(
        "SELECT status FROM analysis_calls WHERE call_id = ?", (call_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"unknown call: {call_id}")
    with conn:
        conn.execute(
            "UPDATE analysis_calls SET status = ?, outcome_json = ?, review_at = ? "
            "WHERE call_id = ?",
            (status, json.dumps({"outcome": outcome or {}, "notes": notes}, sort_keys=True),
             reviewed_at, call_id),
        )
        conn.execute(
            "INSERT INTO analysis_call_history(call_id,effective_at,status,review_at) VALUES(?,?,?,?)",
            (call_id, reviewed_at, status, reviewed_at),
        )
