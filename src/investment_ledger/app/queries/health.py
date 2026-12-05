"""DataHealthService: one honest summary of "can these numbers be trusted".

Reads only existing tables; every issue names what it affects and what to do
next (docs/web-design.md §7.4). Missing data is a state, never a zero."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date, timezone
from typing import Mapping, Sequence

from ..calendar import register_utc_clock, DEFAULT_EXCHANGE, calendar_status, latest_trading_day
from ...cockpit_history import end_of_day, next_midnight
from ...replay import market_inputs_at
from ...macro_models import load_indicator_registry
from ...macro_evaluation import feature_health_rows


@dataclass(frozen=True)
class HealthIssue:
    code: str
    severity: str  # info | warning | blocking
    subject_type: str
    subject_id: str
    detail: str
    affects: tuple[str, ...]
    remediation: str


@dataclass(frozen=True)
class DataHealth:
    status: str  # green | yellow | red | unknown
    blocking: tuple[HealthIssue, ...] = ()
    warnings: tuple[HealthIssue, ...] = ()
    infos: tuple[HealthIssue, ...] = ()
    checked_at: str = ""
    issues: tuple[HealthIssue, ...] = field(default=())

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "blocking": [issue.__dict__ for issue in self.blocking],
            "warnings": [issue.__dict__ for issue in self.warnings],
            "checked_at": self.checked_at,
        }


_BLOCKING_AFFECTS = {
    "snapshot_missing": ("risk_check", "comparison"),
    "snapshot_unverified": ("risk_check", "comparison"),
    "price_missing": ("risk_check", "comparison"),
    "classification_missing": ("risk_check", "universe"),
    "universe_missing": ("decision",),
    "cash_event_unapplied": ("risk_check",),
    "macro_series_missing": ("macro_state", "macro_replay"),
    "macro_source_unknown": ("macro_state", "macro_replay"),
    "macro_replay_blocked": ("macro_replay", "macro_rule_evaluation"),
    "macro_samples_insufficient": ("macro_state", "macro_rule_evaluation"),
}


def _issue(code: str, severity: str, subject_type: str, subject_id: str, detail: str, remediation: str) -> HealthIssue:
    return HealthIssue(
        code=code,
        severity=severity,
        subject_type=subject_type,
        subject_id=subject_id,
        detail=detail,
        affects=_BLOCKING_AFFECTS.get(code, ("dashboard",)),
        remediation=remediation,
    )


def _reference_trading_day(conn: sqlite3.Connection, as_of: date) -> date:
    register_utc_clock(conn)
    from_calendar = latest_trading_day(conn, as_of, DEFAULT_EXCHANGE)
    row = conn.execute("SELECT MAX(trade_date) AS day FROM market_prices WHERE trade_date <= ? "
                       "AND utc_instant(ingested_at) < utc_instant(?)",
                       (as_of.isoformat(), next_midnight(as_of))).fetchone()
    from_prices = None if row is None or row["day"] is None else date.fromisoformat(row["day"])
    # A truncated calendar is not evidence that the market stopped trading.
    if not conn.execute("SELECT 1 FROM exchange_calendar WHERE exchange=? AND trade_date=?",
                        (DEFAULT_EXCHANGE, as_of.isoformat())).fetchone():
        from datetime import timedelta
        candidate = as_of - timedelta(days=max(0, as_of.weekday() - 4))
        from_calendar = max(candidate, from_calendar or candidate)
    candidates = [day for day in (from_calendar, from_prices) if day is not None]
    if not candidates:
        return as_of
    return min(max(candidates), as_of)


class DataHealthService:
    """Aggregate health for one account (or the whole ledger when None)."""

    def evaluate(
        self, conn: sqlite3.Connection, *, as_of: date, account_id: str | None = None
    ) -> DataHealth:
        register_utc_clock(conn)
        issues: list[HealthIssue] = []
        accounts = [
            row["account_id"]
            for row in conn.execute(
                "SELECT account_id FROM accounts WHERE utc_instant(created_at) < utc_instant(?) ORDER BY created_at, account_id", (next_midnight(as_of),)
            )
        ]
        if account_id is not None:
            if account_id not in accounts:
                accounts = []
                issues.append(_issue(
                    "account_missing", "blocking", "account", "unknown",
                    "指定的账户不存在", "核对账户引用",
                ))
            else:
                accounts = [account_id]
        has_macro_data = self._has_macro_data(conn, as_of)
        if not accounts and account_id is None and not has_macro_data:
            return DataHealth(status="unknown", checked_at=as_of.isoformat(), issues=())

        has_account_scope = bool(accounts) or account_id is not None
        for account in accounts:
            issues.extend(self._account_issues(conn, as_of, account))
        if has_macro_data:
            issues.extend(self._macro_issues(conn, as_of))
        if has_account_scope:
            issues.extend(self._universe_issues(conn, as_of))
            issues.extend(self._decision_issues(conn, as_of))
        issues.extend(self._import_issues(conn, as_of))
        status = calendar_status(conn, as_of=as_of)
        if status.get("populated") and status.get("calendar_unverified"):
            issues.append(_issue(
                "calendar_unverified", "warning", "calendar", DEFAULT_EXCHANGE,
                "交易日历存在未核实行", "人工核对后标记 verified",
            ))

        blocking = tuple(issue for issue in issues if issue.severity == "blocking")
        warnings = tuple(issue for issue in issues if issue.severity == "warning")
        infos = tuple(issue for issue in issues if issue.severity == "info")
        if blocking:
            status_text = "red"
        elif warnings:
            status_text = "yellow"
        else:
            status_text = "green"
        return DataHealth(
            status=status_text,
            blocking=blocking,
            warnings=warnings,
            infos=infos,
            checked_at=as_of.isoformat(),
            issues=tuple(issues),
        )

    @staticmethod
    def _has_macro_data(conn: sqlite3.Connection, as_of: date) -> bool:
        # Registry rows have no creation timestamp. Require a dated observation or run.
        return bool(conn.execute("""
            SELECT EXISTS(SELECT 1 FROM analysis_observations WHERE known_at <= :cutoff AND period_end <= :day)
            OR EXISTS(SELECT 1 FROM analysis_releases WHERE known_at <= :cutoff)
            OR EXISTS(SELECT 1 FROM analysis_features WHERE known_at <= :cutoff AND as_of <= :day)
            OR EXISTS(SELECT 1 FROM analysis_composite_values WHERE known_at <= :cutoff AND as_of <= :day)
            OR EXISTS(SELECT 1 FROM analysis_rule_evaluations WHERE created_at <= :cutoff AND test_end <= :day)
        """, {"day": as_of.isoformat(), "cutoff": end_of_day(as_of).astimezone(timezone.utc).isoformat()}).fetchone()[0])

    def _macro_issues(self, conn: sqlite3.Connection, as_of: date) -> Sequence[HealthIssue]:
        from datetime import timedelta

        issues: list[HealthIssue] = []
        params = {"day": as_of.isoformat(), "cutoff": end_of_day(as_of).astimezone(timezone.utc).isoformat()}
        registry_ids = set(load_indicator_registry().definitions)
        stored_rows = conn.execute(
            "SELECT series_id, source, verification_status FROM analysis_series "
            "WHERE series_id IN (SELECT series_id FROM analysis_observations WHERE known_at <= :cutoff AND period_end <= :day "
            "UNION SELECT series_id FROM analysis_releases WHERE known_at <= :cutoff) ORDER BY series_id", params
        ).fetchall()
        stored_ids = {str(row["series_id"]) for row in stored_rows}
        for series_id in sorted(registry_ids - stored_ids):
            issues.append(_issue(
                "macro_series_missing", "blocking", "macro_series", series_id,
                f"宏观序列 {series_id} 尚未导入", "导入该序列并核实来源",
            ))
        unknown_tokens = {"", "unknown", "unknown-source", "未核查", "未知"}
        for row in stored_rows:
            if str(row["source"] or "").strip().lower() in unknown_tokens:
                issues.append(_issue(
                    "macro_source_unknown", "blocking", "macro_series", row["series_id"],
                    f"宏观序列 {row['series_id']} 的来源未核查", "补充可追溯来源并核验",
                ))
        for row in conn.execute(
            "SELECT observation_id, series_id, source_name FROM analysis_observations "
            "WHERE lower(trim(source_name)) IN ('', 'unknown', 'unknown-source', '未核查', '未知') "
            "AND known_at <= :cutoff AND period_end <= :day", params
        ):
            issues.append(_issue(
                "macro_source_unknown", "blocking", "macro_observation", row["observation_id"],
                f"观测 {row['series_id']} 的来源未核查", "补充原始来源",
            ))
        stale_cutoff = as_of - timedelta(days=7)
        for row in conn.execute(
            "SELECT release_id, series_id, scheduled_at FROM analysis_releases "
            "WHERE status = 'scheduled' AND scheduled_at IS NOT NULL AND known_at <= :cutoff", params
        ):
            try:
                scheduled = date.fromisoformat(str(row["scheduled_at"])[:10])
            except ValueError:
                continue
            if scheduled < stale_cutoff:
                issues.append(_issue(
                    "macro_release_stale", "warning", "macro_release", row["release_id"],
                    f"{row['series_id']} 的发布日程截至 {row['scheduled_at']} 仍未更新",
                    "核对发布状态或标记取消",
                ))
        insufficient, blocked = feature_health_rows(conn, params["day"], params["cutoff"])
        for row in insufficient:
            issues.append(_issue(
                "macro_samples_insufficient", "blocking", "macro_feature",
                f"{row['feature_id']}@{row['as_of']}",
                f"特征状态为 {row['status']}，样本数 {row['sample_size']}",
                "补齐时点数据后重新计算特征",
            ))
        for row in blocked:
            issues.append(_issue(
                "macro_replay_blocked", "blocking", "macro_replay",
                f"{row[0]}@{row[1]}", "回放依赖在目标时点不可用或被数据质量阻断",
                "检查 known_at、来源和缺失输入后重新回放",
            ))
        return issues

    def _account_issues(
        self, conn: sqlite3.Connection, as_of: date, account_id: str
    ) -> Sequence[HealthIssue]:
        issues: list[HealthIssue] = []
        snapshot = conn.execute(
            "SELECT as_of_date, verification_status FROM account_snapshots "
            "WHERE account_id = ? AND as_of_date <= ? ORDER BY as_of_date DESC LIMIT 1",
            (account_id, as_of.isoformat()),
        ).fetchone()
        if snapshot is None:
            issues.append(_issue(
                "snapshot_missing", "blocking", "account", "snapshot",
                "没有可用的账户快照", "导入持仓与账户汇总",
            ))
            return issues
        snapshot_date = date.fromisoformat(snapshot["as_of_date"])
        if snapshot["verification_status"] != "verified":
            issues.append(_issue(
                "snapshot_unverified", "blocking", "account", snapshot["as_of_date"],
                f"{snapshot['as_of_date']} 快照未对平或未核实", "补齐账户汇总后重新导入",
            ))
        reference_day = _reference_trading_day(conn, as_of)
        if snapshot_date < reference_day:
            issues.append(_issue(
                "snapshot_stale", "warning", "account", snapshot["as_of_date"],
                f"快照截至 {snapshot['as_of_date']}，最近完整交易日 {reference_day.isoformat()}",
                "导入最近交易日持仓",
            ))
        from .portfolios import holdings_at
        holdings = holdings_at(conn, account_id, as_of)
        if holdings.status == "incomplete":
            issues.append(_issue("state_replay_incomplete", "blocking", "account", snapshot["as_of_date"],
                                 "快照后的账户状态无法完整重建", "核对交易、资金流水和最新持仓"))
        held = holdings.positions
        prices, classes = market_inputs_at(conn, as_of.isoformat(), tuple(held), end_of_day(as_of))
        for symbol in held:
            price = prices.get(symbol)
            if price is None:
                issues.append(_issue(
                    "price_missing", "blocking", "symbol", symbol,
                    f"{symbol} 没有当时可见的行情", "导入该标的行情",
                ))
            elif date.fromisoformat(price["trade_date"]) < reference_day:
                issues.append(_issue(
                    "price_stale", "warning", "symbol", symbol,
                    f"{symbol} 行情截至 {price['trade_date']}", f"导入 {reference_day.isoformat()} 行情",
                ))
            classification = classes.get(symbol)
            if classification is None:
                expired = conn.execute(
                    "SELECT MAX(valid_to) AS last FROM instrument_classifications WHERE symbol = ? AND valid_to < ? "
                    "AND utc_instant(known_at) < utc_instant(?)",
                    (symbol, as_of.isoformat(), next_midnight(as_of)),
                ).fetchone()
                if expired is not None and expired["last"] is not None:
                    issues.append(_issue(
                        "classification_expired", "warning", "symbol", symbol,
                        f"{symbol} 分类有效期至 {expired['last']}", "更新时点分类",
                    ))
                else:
                    issues.append(_issue(
                        "classification_missing", "blocking", "symbol", symbol,
                        f"{symbol} 没有时点分类", "导入并核实分类",
                    ))
            elif classification["verification_status"] != "verified":
                issues.append(_issue(
                    "classification_unverified", "warning", "symbol", symbol,
                    f"{symbol} 分类未核实", "人工复核分类",
                ))
        return issues

    def _universe_issues(self, conn: sqlite3.Connection, as_of: date) -> Sequence[HealthIssue]:
        from datetime import timedelta

        issues: list[HealthIssue] = []
        monday = as_of - timedelta(days=as_of.weekday())
        row = conn.execute(
            "SELECT snapshot_id, created_at FROM universe_snapshots WHERE week_start = ? AND utc_instant(created_at) < utc_instant(?)",
            (monday.isoformat(), next_midnight(as_of)),
        ).fetchone()
        if row is None:
            issues.append(_issue(
                "universe_missing", "blocking", "universe", monday.isoformat(),
                f"本周（{monday.isoformat()} 起）未冻结股票池", "冻结本周股票池",
            ))
        else:
            stale = conn.execute(
                "SELECT COUNT(*) AS n FROM universe_members "
                "WHERE snapshot_id = ? AND exclusion_reason = 'stale_watchlist'",
                (row["snapshot_id"],),
            ).fetchone()["n"]
            if stale:
                issues.append(_issue(
                    "universe_stale_watchlist", "warning", "universe", row["snapshot_id"],
                    f"{stale} 个观察池标的因观察池过期被排除", "更新观察池后重新冻结",
                ))
        return issues

    def _decision_issues(self, conn: sqlite3.Connection, as_of: date) -> Sequence[HealthIssue]:
        issues: list[HealthIssue] = []
        reference_day = _reference_trading_day(conn, as_of)
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM decision_batches WHERE as_of_date = ? AND utc_instant(created_at) < utc_instant(?)",
            (reference_day.isoformat(), next_midnight(as_of)),
        ).fetchone()
        if row["n"] == 0:
            issues.append(_issue(
                "decision_missing", "warning", "decision", reference_day.isoformat(),
                f"{reference_day.isoformat()} 没有冻结决策", "准备并冻结决策包",
            ))
        late = conn.execute(
            "SELECT batch_id, as_of_date FROM decision_batches WHERE status = 'late' "
            "AND as_of_date BETWEEN date(?, '-14 days') AND ? AND utc_instant(created_at) < utc_instant(?) ORDER BY as_of_date DESC",
            (as_of.isoformat(), as_of.isoformat(), next_midnight(as_of)),
        ).fetchall()
        for batch in late:
            issues.append(_issue(
                "decision_late", "warning", "decision_batch", batch["batch_id"],
                f"{batch['as_of_date']} 决策晚于执行截止（late）", "次日按时冻结或明确补录原因",
            ))
        return issues

    def _import_issues(self, conn: sqlite3.Connection, as_of: date) -> Sequence[HealthIssue]:
        issues: list[HealthIssue] = []
        for row in conn.execute(
            "SELECT batch_id, source_kind, imported_at FROM import_batches "
            "WHERE status = 'failed' AND utc_instant(imported_at) < utc_instant(?) ORDER BY imported_at DESC LIMIT 20",
            (next_midnight(as_of),),
        ):
            issues.append(_issue(
                "import_failed", "warning", "import_batch", row["batch_id"],
                f"{row['source_kind']} 导入失败（{row['imported_at']}）", "修正文件后重试导入",
            ))
        return issues


def summarize(health: DataHealth) -> Mapping[str, int]:
    return {
        "blocking": len(health.blocking),
        "warnings": len(health.warnings),
    }
