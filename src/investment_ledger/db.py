from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Iterator

from .ids import sha256_bytes
from .locks import exclusive_lock


SCHEMA_VERSION = "8"

LEGACY_SCHEMA_VERSIONS = frozenset({"1", "2", "3", "4", "5", "6", "7"})
_LOCK_TIMEOUT_SECONDS = 30.0

REQUIRED_TABLES = {
    "accounts",
    "account_snapshots",
    "cash_events",
    "daily_portfolios",
    "decision_snapshots",
    "import_batches",
    "instrument_classifications",
    "instruments",
    "market_prices",
    "replay_events",
    "replay_runs",
    "rule_versions",
    "schema_meta",
    "trades",
}

COMPARISON_TABLES = frozenset({
    "account_snapshot_positions",
    "corporate_actions",
    "universe_snapshots",
    "universe_members",
    "decision_batches",
    "decision_orders",
    "decision_active_slots",
    "comparison_runs",
    "comparison_events",
    "comparison_daily_portfolios",
    "comparison_daily_positions",
    "weekly_scorecards",
    "rule_experiments",
})

REQUIRED_TABLES = REQUIRED_TABLES | COMPARISON_TABLES

WEB_TABLES = frozenset({
    "schema_migrations",
    "exchange_calendar",
    "ingest_uploads",
    "job_runs",
    "audit_log",
    "documents",
    "report_artifacts",
    "active_rules",
    "api_tokens",
})

ANALYSIS_TABLES = frozenset({
    "analysis_sectors",
    "analysis_sector_members",
    "analysis_sector_states",
    "analysis_inference_runs",
    "analysis_weight_sets",
    "analysis_calls",
    "analysis_call_history",
    "analysis_sector_state_history",
    "rule_activations",
})

MACRO_TABLES = frozenset({
    "analysis_series",
    "analysis_observations",
    "analysis_releases",
    "analysis_transforms",
    "analysis_features",
    "analysis_composites",
    "analysis_composite_values",
    "analysis_policy_events",
    "analysis_transmission_edges",
    "analysis_scenarios",
    "analysis_instrument_exposures",
    "analysis_rule_evaluations",
})

REQUIRED_TABLES = REQUIRED_TABLES | WEB_TABLES | ANALYSIS_TABLES | MACRO_TABLES

BASE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    account_id TEXT PRIMARY KEY,
    broker TEXT NOT NULL,
    account_type TEXT NOT NULL DEFAULT 'cash',
    base_currency TEXT NOT NULL DEFAULT 'CNY',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS import_batches (
    batch_id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(account_id),
    broker TEXT NOT NULL,
    source_path TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    imported_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('running', 'success', 'failed')),
    raw_rows INTEGER NOT NULL DEFAULT 0,
    imported_rows INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    source_kind TEXT NOT NULL DEFAULT 'trades',
    UNIQUE(account_id, file_sha256)
);

CREATE TABLE IF NOT EXISTS instruments (
    symbol TEXT PRIMARY KEY,
    exchange TEXT NOT NULL,
    name TEXT NOT NULL,
    asset_type TEXT NOT NULL DEFAULT 'equity'
);

CREATE TABLE IF NOT EXISTS trades (
    trade_id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES import_batches(batch_id),
    account_id TEXT NOT NULL REFERENCES accounts(account_id),
    source_row INTEGER NOT NULL,
    traded_at TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    symbol TEXT NOT NULL REFERENCES instruments(symbol),
    name TEXT NOT NULL,
    business_type TEXT NOT NULL,
    raw_business_type TEXT NOT NULL,
    quantity TEXT NOT NULL,
    price TEXT NOT NULL,
    settlement_amount TEXT NOT NULL,
    fee TEXT,
    financing INTEGER NOT NULL DEFAULT 0 CHECK(financing IN (0, 1)),
    trade_class TEXT,
    framework_permission TEXT,
    debt_before TEXT,
    debt_after TEXT,
    UNIQUE(batch_id, source_row)
);

CREATE INDEX IF NOT EXISTS idx_trades_account_date
    ON trades(account_id, traded_at, source_row);

CREATE TABLE IF NOT EXISTS cash_events (
    event_id TEXT PRIMARY KEY,
    batch_id TEXT REFERENCES import_batches(batch_id),
    account_id TEXT NOT NULL REFERENCES accounts(account_id),
    event_at TEXT NOT NULL,
    event_type TEXT NOT NULL,
    amount TEXT NOT NULL,
    source_row INTEGER,
    note TEXT
);

CREATE TABLE IF NOT EXISTS account_snapshots (
    account_id TEXT NOT NULL REFERENCES accounts(account_id),
    as_of_date TEXT NOT NULL,
    net_asset TEXT,
    cash TEXT,
    debt TEXT,
    stock_market_value TEXT,
    maintenance_ratio TEXT,
    source_batch_id TEXT REFERENCES import_batches(batch_id),
    verification_status TEXT NOT NULL DEFAULT 'unverified'
        CHECK(verification_status IN ('verified', 'unverified')),
    verification_reasons_json TEXT NOT NULL DEFAULT '[]',
    reconciliation_tolerance TEXT NOT NULL DEFAULT '1.00',
    PRIMARY KEY(account_id, as_of_date)
);

CREATE TABLE IF NOT EXISTS instrument_classifications (
    classification_id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL REFERENCES instruments(symbol),
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    stock_type TEXT,
    framework_bucket TEXT,
    industry TEXT,
    industry_chain TEXT,
    profit_driver TEXT,
    trade_risk TEXT,
    verification_status TEXT NOT NULL CHECK(verification_status IN ('verified', 'unverified')),
    source TEXT NOT NULL,
    CHECK(valid_to IS NULL OR valid_to >= valid_from)
);

CREATE INDEX IF NOT EXISTS idx_classifications_symbol_validity
    ON instrument_classifications(symbol, valid_from, valid_to);

CREATE TABLE IF NOT EXISTS market_prices (
    symbol TEXT NOT NULL REFERENCES instruments(symbol),
    trade_date TEXT NOT NULL,
    open TEXT,
    high TEXT NOT NULL,
    low TEXT NOT NULL,
    close TEXT NOT NULL,
    volume TEXT,
    adjustment TEXT NOT NULL DEFAULT 'unknown',
    source TEXT NOT NULL,
    PRIMARY KEY(symbol, trade_date, adjustment)
);

CREATE TABLE IF NOT EXISTS decision_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    as_of_date TEXT NOT NULL,
    available_at TEXT NOT NULL DEFAULT '9999-12-31T23:59:59+00:00',
    scope_type TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    signal_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    verification_status TEXT NOT NULL CHECK(verification_status IN ('verified', 'unverified')),
    source TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rule_versions (
    rule_id TEXT PRIMARY KEY,
    rules_json TEXT NOT NULL,
    rules_sha256 TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS replay_runs (
    run_id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(account_id),
    date_from TEXT NOT NULL,
    date_to TEXT NOT NULL,
    rule_id TEXT NOT NULL REFERENCES rule_versions(rule_id),
    input_sha256 TEXT NOT NULL,
    initial_state_json TEXT NOT NULL,
    sample_label TEXT NOT NULL CHECK(sample_label IN ('in_sample', 'out_of_sample')),
    status TEXT NOT NULL CHECK(status IN ('running', 'success', 'failed', 'incomplete')),
    started_at TEXT NOT NULL,
    completed_at TEXT,
    error TEXT
);

CREATE TABLE IF NOT EXISTS replay_events (
    run_id TEXT NOT NULL REFERENCES replay_runs(run_id),
    scenario TEXT NOT NULL,
    sequence_no INTEGER NOT NULL,
    trade_id TEXT NOT NULL REFERENCES trades(trade_id),
    decision TEXT NOT NULL,
    executed_quantity TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    detail TEXT,
    PRIMARY KEY(run_id, scenario, sequence_no)
);

CREATE TABLE IF NOT EXISTS daily_portfolios (
    run_id TEXT NOT NULL REFERENCES replay_runs(run_id),
    scenario TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    cash TEXT NOT NULL,
    debt TEXT NOT NULL,
    market_value TEXT NOT NULL,
    net_asset TEXT NOT NULL,
    drawdown TEXT,
    complete INTEGER NOT NULL CHECK(complete IN (0, 1)),
    missing_data_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY(run_id, scenario, trade_date)
);
"""


COMPARISON_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS account_snapshot_positions (
    account_id TEXT NOT NULL REFERENCES accounts(account_id),
    as_of_date TEXT NOT NULL,
    symbol TEXT NOT NULL REFERENCES instruments(symbol),
    source_batch_id TEXT REFERENCES import_batches(batch_id),
    name TEXT NOT NULL,
    quantity TEXT NOT NULL,
    available_quantity TEXT,
    average_cost TEXT,
    market_price TEXT,
    market_value TEXT,
    financed_quantity TEXT,
    financed_debt TEXT,
    verification_status TEXT NOT NULL
        CHECK(verification_status IN ('verified', 'unverified')),
    PRIMARY KEY(account_id, as_of_date, symbol)
);

CREATE TABLE IF NOT EXISTS corporate_actions (
    action_id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(account_id),
    symbol TEXT NOT NULL REFERENCES instruments(symbol),
    source_batch_id TEXT REFERENCES import_batches(batch_id),
    action_date TEXT NOT NULL,
    action_type TEXT NOT NULL,
    cash_amount TEXT,
    cash_per_share TEXT,
    quantity_delta TEXT,
    share_ratio TEXT,
    verification_status TEXT NOT NULL
        CHECK(verification_status IN ('verified', 'unverified')),
    source_row INTEGER,
    note TEXT
);

CREATE TABLE IF NOT EXISTS universe_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    week_start TEXT NOT NULL UNIQUE,
    cutoff_ts TEXT NOT NULL,
    account_id TEXT NOT NULL REFERENCES accounts(account_id),
    holdings_as_of TEXT NOT NULL,
    source_hashes_json TEXT NOT NULL,
    content_sha256 TEXT NOT NULL UNIQUE,
    schema_version TEXT NOT NULL,
    verification_status TEXT NOT NULL
        CHECK(verification_status IN ('verified', 'unverified')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS universe_members (
    snapshot_id TEXT NOT NULL REFERENCES universe_snapshots(snapshot_id),
    symbol TEXT NOT NULL REFERENCES instruments(symbol),
    name TEXT NOT NULL,
    stage TEXT NOT NULL
        CHECK(stage IN ('holding', 'watch', 'candidate', 'buy_zone')),
    source TEXT NOT NULL,
    eligible INTEGER NOT NULL CHECK(eligible IN (0, 1)),
    classification_status TEXT NOT NULL
        CHECK(classification_status IN ('verified', 'unverified')),
    exclusion_reason TEXT,
    PRIMARY KEY(snapshot_id, symbol)
);

CREATE TABLE IF NOT EXISTS decision_batches (
    batch_id TEXT PRIMARY KEY,
    as_of_date TEXT NOT NULL,
    cutoff_ts TEXT NOT NULL,
    execution_cutoff_ts TEXT NOT NULL,
    next_session_date TEXT NOT NULL,
    universe_snapshot_id TEXT NOT NULL REFERENCES universe_snapshots(snapshot_id),
    rule_id TEXT NOT NULL REFERENCES rule_versions(rule_id),
    intent_source TEXT NOT NULL,
    model_provider TEXT,
    model_id TEXT,
    generation_json TEXT NOT NULL,
    input_sha256 TEXT NOT NULL,
    output_sha256 TEXT NOT NULL,
    schema_version TEXT NOT NULL,
    verification_status TEXT NOT NULL
        CHECK(verification_status IN ('verified', 'unverified')),
    status TEXT NOT NULL CHECK(status IN (
        'draft', 'ready', 'late', 'superseded', 'invalid',
        'running', 'success', 'failed', 'incomplete'
    )),
    supersedes_batch_id TEXT REFERENCES decision_batches(batch_id),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS decision_orders (
    decision_id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES decision_batches(batch_id),
    track TEXT NOT NULL CHECK(track IN ('actual', 'filtered', 'shadow', 'hold')),
    sequence_no INTEGER NOT NULL,
    symbol TEXT NOT NULL REFERENCES instruments(symbol),
    action TEXT NOT NULL,
    trade_type TEXT NOT NULL,
    permission TEXT NOT NULL,
    target_weight TEXT,
    max_weight TEXT,
    risk_budget_r TEXT,
    stress_stop_price TEXT,
    max_open_gap_pct TEXT,
    logic_invalidation TEXT,
    valid_from TEXT NOT NULL,
    valid_until TEXT NOT NULL,
    reason_codes_json TEXT NOT NULL,
    evidence_snapshot_ids_json TEXT NOT NULL,
    verification_status TEXT NOT NULL
        CHECK(verification_status IN ('verified', 'unverified')),
    UNIQUE(batch_id, track, sequence_no)
);

CREATE TABLE IF NOT EXISTS decision_active_slots (
    as_of_date TEXT NOT NULL,
    track TEXT NOT NULL CHECK(track IN ('actual', 'filtered', 'shadow', 'hold')),
    batch_id TEXT NOT NULL REFERENCES decision_batches(batch_id),
    PRIMARY KEY(as_of_date, track)
);

CREATE TABLE IF NOT EXISTS comparison_runs (
    run_id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(account_id),
    date_from TEXT NOT NULL,
    date_to TEXT NOT NULL,
    opening_snapshot_date TEXT NOT NULL,
    opening_state_json TEXT NOT NULL,
    opening_state_sha256 TEXT NOT NULL,
    universe_snapshot_id TEXT NOT NULL REFERENCES universe_snapshots(snapshot_id),
    rule_id TEXT NOT NULL REFERENCES rule_versions(rule_id),
    cost_model_json TEXT NOT NULL,
    input_sha256 TEXT NOT NULL UNIQUE,
    sample_label TEXT NOT NULL CHECK(sample_label IN ('backfill_unverified', 'forward')),
    status TEXT NOT NULL CHECK(status IN ('running', 'success', 'failed', 'incomplete')),
    started_at TEXT NOT NULL,
    completed_at TEXT,
    error TEXT
);

CREATE TABLE IF NOT EXISTS comparison_events (
    run_id TEXT NOT NULL REFERENCES comparison_runs(run_id),
    track TEXT NOT NULL CHECK(track IN ('actual', 'filtered', 'shadow', 'hold')),
    sequence_no INTEGER NOT NULL,
    source_type TEXT NOT NULL,
    source_id TEXT,
    intent_source TEXT NOT NULL,
    decision_date TEXT,
    execution_date TEXT,
    symbol TEXT REFERENCES instruments(symbol),
    action TEXT NOT NULL,
    requested_quantity TEXT,
    filled_quantity TEXT,
    requested_weight TEXT,
    fill_price TEXT,
    gross_amount TEXT,
    commission TEXT,
    stamp_duty TEXT,
    fees TEXT,
    slippage TEXT,
    execution_status TEXT NOT NULL CHECK(execution_status IN (
        'pending', 'filled', 'partial', 'blocked', 'rejected', 'unavailable'
    )),
    reason_codes_json TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    PRIMARY KEY(run_id, track, sequence_no)
);

CREATE TABLE IF NOT EXISTS comparison_daily_portfolios (
    run_id TEXT NOT NULL REFERENCES comparison_runs(run_id),
    track TEXT NOT NULL CHECK(track IN ('actual', 'filtered', 'shadow', 'hold')),
    trade_date TEXT NOT NULL,
    cash TEXT NOT NULL,
    debt TEXT NOT NULL,
    market_value TEXT,
    net_asset TEXT,
    external_flow TEXT NOT NULL,
    drawdown TEXT,
    complete INTEGER NOT NULL CHECK(complete IN (0, 1)),
    missing_data_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY(run_id, track, trade_date)
);

CREATE TABLE IF NOT EXISTS comparison_daily_positions (
    run_id TEXT NOT NULL REFERENCES comparison_runs(run_id),
    track TEXT NOT NULL CHECK(track IN ('actual', 'filtered', 'shadow', 'hold')),
    trade_date TEXT NOT NULL,
    symbol TEXT NOT NULL REFERENCES instruments(symbol),
    quantity TEXT NOT NULL,
    average_cost TEXT,
    market_price TEXT,
    market_value TEXT,
    complete INTEGER NOT NULL CHECK(complete IN (0, 1)),
    PRIMARY KEY(run_id, track, trade_date, symbol)
);

CREATE TABLE IF NOT EXISTS weekly_scorecards (
    scorecard_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES comparison_runs(run_id),
    track TEXT NOT NULL CHECK(track IN ('actual', 'filtered', 'shadow', 'hold')),
    week_start TEXT NOT NULL,
    process_score TEXT,
    risk_score TEXT,
    execution_score TEXT,
    total_score TEXT,
    evidence_completeness TEXT NOT NULL,
    comparable INTEGER NOT NULL CHECK(comparable IN (0, 1)),
    component_json TEXT NOT NULL,
    unavailable_json TEXT NOT NULL,
    performance_json TEXT NOT NULL,
    scoring_sha256 TEXT NOT NULL,
    report_version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(run_id, track, scoring_sha256)
);

CREATE TABLE IF NOT EXISTS rule_experiments (
    experiment_id TEXT PRIMARY KEY,
    rule_key TEXT NOT NULL,
    lifecycle_status TEXT NOT NULL CHECK(lifecycle_status IN (
        'observation', 'candidate', 'testing', 'promoted', 'rejected'
    )),
    trigger_evidence_json TEXT NOT NULL,
    old_rule_json TEXT NOT NULL,
    proposed_rule_json TEXT NOT NULL,
    sample_thresholds_json TEXT NOT NULL,
    start_date TEXT,
    end_date TEXT,
    metrics_json TEXT NOT NULL,
    decision TEXT,
    approved_by TEXT,
    approved_at TEXT,
    approval_note TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


# Schema v3 (web/application layer). Each statement is idempotent so that a
# partially interrupted migration can be retried safely.
V3_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS schema_migrations (
        version INTEGER PRIMARY KEY,
        description TEXT NOT NULL,
        checksum TEXT NOT NULL,
        applied_at TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS exchange_calendar (
        exchange TEXT NOT NULL,
        trade_date TEXT NOT NULL,
        is_open INTEGER NOT NULL CHECK(is_open IN (0, 1)),
        session_open_at TEXT,
        session_close_at TEXT,
        source TEXT NOT NULL,
        verification_status TEXT NOT NULL
            CHECK(verification_status IN ('verified', 'unverified')),
        PRIMARY KEY(exchange, trade_date)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS ingest_uploads (
        upload_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        original_name TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        sha256 TEXT NOT NULL,
        relative_path TEXT NOT NULL,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        created_by TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS job_runs (
        job_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        status TEXT NOT NULL
            CHECK(status IN ('queued', 'running', 'success', 'failed', 'cancelled')),
        params_json TEXT NOT NULL,
        result_json TEXT,
        error_code TEXT,
        error_detail TEXT,
        requested_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS audit_log (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        audit_id TEXT NOT NULL UNIQUE,
        occurred_at TEXT NOT NULL,
        actor TEXT NOT NULL,
        action TEXT NOT NULL,
        subject_type TEXT NOT NULL,
        subject_id TEXT,
        request_id TEXT,
        detail_json TEXT NOT NULL,
        prev_hash TEXT NOT NULL,
        entry_hash TEXT NOT NULL
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_audit_log_occurred_at
        ON audit_log(occurred_at);
    """,
    """
    CREATE TABLE IF NOT EXISTS documents (
        document_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        document_key TEXT NOT NULL,
        version INTEGER NOT NULL,
        content_markdown TEXT NOT NULL,
        content_sha256 TEXT NOT NULL,
        created_at TEXT NOT NULL,
        created_by TEXT NOT NULL,
        subject_type TEXT,
        subject_id TEXT,
        supersedes_document_id TEXT REFERENCES documents(document_id),
        UNIQUE(kind, document_key, version),
        UNIQUE(kind, document_key, content_sha256)
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_documents_subject
        ON documents(subject_type, subject_id);
    """,
    """
    CREATE TABLE IF NOT EXISTS report_artifacts (
        artifact_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        run_id TEXT,
        file_name TEXT NOT NULL,
        relative_path TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE(kind, run_id, file_name, sha256)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS active_rules (
        scope TEXT PRIMARY KEY,
        rule_id TEXT NOT NULL,
        activated_at TEXT NOT NULL,
        activated_by TEXT NOT NULL,
        note TEXT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS api_tokens (
        token_id TEXT PRIMARY KEY,
        label TEXT NOT NULL,
        token_sha256 TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL,
        last_used_at TEXT,
        revoked_at TEXT
    );
    """,
)

# v3 column increments: (table, column, DDL) applied only when the column is
# missing; additive only, never rewriting historical rows.
V3_COLUMN_INCREMENTS: tuple[tuple[str, str, str], ...] = (
    ("accounts", "display_name", "ALTER TABLE accounts ADD COLUMN display_name TEXT;"),
    ("accounts", "account_ref", "ALTER TABLE accounts ADD COLUMN account_ref TEXT;"),
    ("import_batches", "source_name", "ALTER TABLE import_batches ADD COLUMN source_name TEXT;"),
    ("market_prices", "ingested_at", "ALTER TABLE market_prices ADD COLUMN ingested_at TEXT;"),
    ("instrument_classifications", "known_at", "ALTER TABLE instrument_classifications ADD COLUMN known_at TEXT;"),
    ("decision_batches", "packet_json", "ALTER TABLE decision_batches ADD COLUMN packet_json TEXT;"),
    ("decision_batches", "decided_by", "ALTER TABLE decision_batches ADD COLUMN decided_by TEXT;"),
    ("corporate_actions", "announced_at", "ALTER TABLE corporate_actions ADD COLUMN announced_at TEXT;"),
    ("corporate_actions", "ex_date", "ALTER TABLE corporate_actions ADD COLUMN ex_date TEXT;"),
    ("corporate_actions", "pay_date", "ALTER TABLE corporate_actions ADD COLUMN pay_date TEXT;"),
)


def v3_checksum() -> str:
    payload = "\n".join(statement.strip() for statement in V3_STATEMENTS) + "\n" + "\n".join(
        ddl.strip() for _, _, ddl in V3_COLUMN_INCREMENTS
    )
    return sha256_bytes(payload.encode("utf-8"))


# Schema v4 (decision-support P0: sector state machine, evidence cards,
# inference runs, weight sets, falsifiable calls). Design: docs/decision-support-design.md §9.1.
V4_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS analysis_sectors (
        sector_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        parent_id TEXT,
        taxonomy_version TEXT NOT NULL,
        benchmark_id TEXT,
        description TEXT,
        status TEXT NOT NULL CHECK(status IN ('active', 'deprecated'))
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS analysis_sector_members (
        sector_id TEXT NOT NULL REFERENCES analysis_sectors(sector_id),
        symbol TEXT NOT NULL REFERENCES instruments(symbol),
        valid_from TEXT NOT NULL,
        valid_to TEXT,
        weight TEXT,
        source TEXT NOT NULL,
        PRIMARY KEY(sector_id, symbol, valid_from)
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_analysis_sector_members_symbol
        ON analysis_sector_members(symbol, valid_from);
    """,
    """
    CREATE TABLE IF NOT EXISTS analysis_sector_states (
        sector_id TEXT NOT NULL REFERENCES analysis_sectors(sector_id),
        as_of TEXT NOT NULL,
        benchmark_id TEXT NOT NULL,
        previous_state TEXT CHECK(previous_state IN (
            'main_uptrend', 'high_divergence', 'retreat_confirmed',
            'bottom_watch', 'reversal_trial', 'reversal_confirmed'
        )),
        state TEXT NOT NULL CHECK(state IN (
            'main_uptrend', 'high_divergence', 'retreat_confirmed',
            'bottom_watch', 'reversal_trial', 'reversal_confirmed'
        )),
        consecutive_closes INTEGER NOT NULL CHECK(consecutive_closes >= 0),
        scores_json TEXT NOT NULL,
        streaks_json TEXT NOT NULL,
        evidence_json TEXT NOT NULL,
        missing_json TEXT NOT NULL,
        inputs_hash TEXT NOT NULL,
        model_version TEXT NOT NULL,
        known_at TEXT NOT NULL,
        PRIMARY KEY(sector_id, as_of)
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_analysis_sector_states_as_of
        ON analysis_sector_states(as_of);
    """,
    """
    CREATE TABLE IF NOT EXISTS analysis_inference_runs (
        run_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        as_of TEXT NOT NULL,
        known_at TEXT NOT NULL,
        model_version TEXT NOT NULL,
        weights_version TEXT,
        inputs_json TEXT NOT NULL,
        outputs_json TEXT NOT NULL,
        contributions_json TEXT NOT NULL,
        missing_json TEXT NOT NULL,
        confidence TEXT,
        created_at TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS analysis_weight_sets (
        weight_set_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        scope TEXT NOT NULL,
        weights_json TEXT NOT NULL,
        constraints_json TEXT NOT NULL,
        version TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('draft', 'active', 'retired')),
        created_at TEXT NOT NULL,
        created_by TEXT NOT NULL,
        note TEXT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS analysis_calls (
        call_id TEXT PRIMARY KEY,
        subject_type TEXT NOT NULL,
        subject_id TEXT,
        claim TEXT NOT NULL,
        direction TEXT CHECK(direction IN ('up', 'down', 'range', 'neutral', 'unknown')),
        horizon TEXT NOT NULL,
        confidence TEXT CHECK(confidence IN ('low', 'medium', 'high')),
        evidence_json TEXT NOT NULL,
        invalidation TEXT NOT NULL,
        created_at TEXT NOT NULL,
        created_by TEXT NOT NULL,
        review_at TEXT,
        status TEXT NOT NULL CHECK(status IN ('open', 'hit', 'miss', 'void', 'review')),
        outcome_json TEXT,
        decision_impact TEXT
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_analysis_calls_status
        ON analysis_calls(status, review_at);
    """,
)


def v4_checksum() -> str:
    payload = "\n".join(statement.strip() for statement in V4_STATEMENTS)
    return sha256_bytes(payload.encode("utf-8"))


# Schema v5 (macro data, point-in-time features, policy and transmission).
V5_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS analysis_series (
        series_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        scope_type TEXT NOT NULL,
        scope_id TEXT NOT NULL,
        category TEXT NOT NULL CHECK(category IN (
            'growth', 'inflation', 'liquidity', 'credit', 'policy',
            'commodity', 'market', 'flow'
        )),
        frequency TEXT NOT NULL CHECK(frequency IN ('D', 'W', 'M', 'Q', 'E')),
        unit TEXT NOT NULL,
        seasonal_adjustment TEXT NOT NULL CHECK(seasonal_adjustment IN ('SA', 'NSA', 'NA')),
        source TEXT NOT NULL,
        source_url TEXT NOT NULL DEFAULT '',
        license TEXT NOT NULL,
        publication_lag_days INTEGER NOT NULL CHECK(publication_lag_days >= 0),
        revision_policy TEXT NOT NULL CHECK(revision_policy IN ('none', 'occasional', 'regular')),
        verification_status TEXT NOT NULL CHECK(verification_status IN ('verified', 'unverified', 'deprecated')),
        definition_sha256 TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS analysis_observations (
        observation_id TEXT PRIMARY KEY,
        series_id TEXT NOT NULL REFERENCES analysis_series(series_id),
        period_start TEXT,
        period_end TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK(revision >= 0),
        value TEXT NOT NULL,
        published_at TEXT NOT NULL,
        known_at TEXT NOT NULL,
        source_record_id TEXT NOT NULL,
        source_name TEXT NOT NULL,
        verification_status TEXT NOT NULL CHECK(verification_status IN ('verified', 'unverified', 'missing')),
        content_sha256 TEXT NOT NULL,
        UNIQUE(series_id, period_end, revision, source_record_id)
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_analysis_observations_series_known
        ON analysis_observations(series_id, known_at, period_end);
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_analysis_observations_series_period
        ON analysis_observations(series_id, period_end, revision);
    """,
    """
    CREATE TABLE IF NOT EXISTS analysis_releases (
        release_id TEXT PRIMARY KEY,
        series_id TEXT NOT NULL REFERENCES analysis_series(series_id),
        period_end TEXT NOT NULL,
        scheduled_at TEXT,
        actual_at TEXT,
        importance TEXT NOT NULL CHECK(importance IN ('low', 'medium', 'high', 'critical')),
        consensus TEXT,
        actual TEXT,
        surprise TEXT NOT NULL CHECK(surprise IN ('expected', 'unexpected', 'unknown')),
        known_at TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('scheduled', 'released', 'cancelled', 'unknown')),
        source_name TEXT NOT NULL,
        content_sha256 TEXT NOT NULL,
        UNIQUE(series_id, period_end, actual_at, source_name)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS analysis_transforms (
        transform_id TEXT PRIMARY KEY,
        transform_type TEXT NOT NULL,
        input_series_ids_json TEXT NOT NULL,
        parameters_json TEXT NOT NULL,
        version TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('active', 'retired')),
        definition_sha256 TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS analysis_features (
        feature_id TEXT NOT NULL,
        as_of TEXT NOT NULL,
        known_at TEXT NOT NULL,
        value TEXT,
        z_score TEXT,
        percentile TEXT,
        direction TEXT CHECK(direction IN ('up', 'down', 'flat', 'unknown')),
        sample_size INTEGER NOT NULL CHECK(sample_size >= 0),
        status TEXT NOT NULL CHECK(status IN ('ready', 'unverified', 'incomplete', 'stale', 'blocked', 'unknown')),
        inputs_hash TEXT NOT NULL,
        transform_version TEXT NOT NULL,
        missing_json TEXT NOT NULL,
        PRIMARY KEY(feature_id, as_of)
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_analysis_features_as_of
        ON analysis_features(as_of, known_at);
    """,
    """
    CREATE TABLE IF NOT EXISTS analysis_composites (
        composite_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        method TEXT NOT NULL CHECK(method IN ('weighted_zscore', 'diffusion', 'rank')),
        component_ids_json TEXT NOT NULL,
        weights_json TEXT NOT NULL,
        missing_policy TEXT NOT NULL CHECK(missing_policy IN ('fail', 'renormalize')),
        version TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('active', 'retired')),
        definition_sha256 TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS analysis_composite_values (
        composite_id TEXT NOT NULL REFERENCES analysis_composites(composite_id),
        as_of TEXT NOT NULL,
        known_at TEXT NOT NULL,
        value TEXT,
        status TEXT NOT NULL CHECK(status IN ('ready', 'unverified', 'incomplete', 'stale', 'blocked', 'unknown')),
        contribution_json TEXT NOT NULL,
        missing_json TEXT NOT NULL,
        renormalized_weights_json TEXT,
        inputs_hash TEXT NOT NULL,
        PRIMARY KEY(composite_id, as_of)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS analysis_policy_events (
        event_id TEXT PRIMARY KEY,
        category TEXT NOT NULL CHECK(category IN ('monetary', 'fiscal', 'industrial', 'trade', 'regulatory')),
        issuer TEXT NOT NULL,
        direction TEXT NOT NULL CHECK(direction IN ('supportive', 'restrictive', 'neutral', 'unclear')),
        stage TEXT NOT NULL CHECK(stage IN ('rumor', 'consultation', 'announcement', 'decision', 'implementation', 'effect')),
        announced_at TEXT,
        effective_at TEXT,
        decay_days INTEGER CHECK(decay_days IS NULL OR decay_days >= 0),
        expected_status TEXT NOT NULL CHECK(expected_status IN ('expected', 'unexpected', 'unknown')),
        affected_sectors_json TEXT NOT NULL,
        evidence_json TEXT NOT NULL,
        verification_status TEXT NOT NULL CHECK(verification_status IN ('verified', 'unverified')),
        known_at TEXT NOT NULL,
        source_name TEXT NOT NULL,
        content_sha256 TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS analysis_transmission_edges (
        edge_id TEXT PRIMARY KEY,
        source_feature TEXT NOT NULL,
        target_feature TEXT NOT NULL,
        sign TEXT NOT NULL CHECK(sign IN ('positive', 'negative', 'conditional')),
        lag_window_json TEXT NOT NULL,
        applicable_market TEXT NOT NULL,
        applicable_regime TEXT NOT NULL,
        mechanism TEXT NOT NULL,
        required_evidence_json TEXT NOT NULL,
        validation_status TEXT NOT NULL CHECK(validation_status IN ('economic_hypothesis', 'empirical_rule', 'manual_assumption')),
        version TEXT NOT NULL,
        definition_sha256 TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS analysis_scenarios (
        scenario_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        trigger_conditions_json TEXT NOT NULL,
        assumptions_json TEXT NOT NULL,
        transmission_path_json TEXT NOT NULL,
        expected_sector_effects_json TEXT NOT NULL,
        company_evidence_json TEXT NOT NULL,
        invalidation_conditions_json TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('draft', 'active', 'invalidated', 'completed')),
        known_at TEXT NOT NULL,
        inputs_hash TEXT NOT NULL,
        version TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS analysis_instrument_exposures (
        symbol TEXT NOT NULL REFERENCES instruments(symbol),
        factor TEXT NOT NULL,
        value TEXT,
        unit TEXT NOT NULL,
        confidence TEXT NOT NULL CHECK(confidence IN ('low', 'medium', 'high', 'unknown')),
        source TEXT NOT NULL,
        known_at TEXT NOT NULL,
        verification_status TEXT NOT NULL CHECK(verification_status IN ('verified', 'unverified')),
        inputs_hash TEXT NOT NULL,
        PRIMARY KEY(symbol, factor, known_at)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS analysis_rule_evaluations (
        evaluation_id TEXT PRIMARY KEY,
        rule_id TEXT NOT NULL,
        train_start TEXT,
        train_end TEXT,
        test_start TEXT,
        test_end TEXT,
        sample_count INTEGER NOT NULL CHECK(sample_count >= 0),
        coverage TEXT,
        false_positive_count INTEGER NOT NULL CHECK(false_positive_count >= 0),
        false_negative_count INTEGER NOT NULL CHECK(false_negative_count >= 0),
        status TEXT NOT NULL CHECK(status IN ('ready', 'unverified', 'unstable', 'incomplete', 'blocked')),
        metrics_json TEXT NOT NULL,
        inputs_hash TEXT NOT NULL,
        model_version TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    """,
)


def v5_checksum() -> str:
    payload = "\n".join(statement.strip() for statement in V5_STATEMENTS)
    return sha256_bytes(payload.encode("utf-8"))


V6_STATEMENTS = (
    "DROP INDEX IF EXISTS idx_analysis_features_as_of;",
    "ALTER TABLE analysis_features RENAME TO analysis_features_v5;",
    """
    CREATE TABLE IF NOT EXISTS analysis_features (
        feature_id TEXT NOT NULL,
        as_of TEXT NOT NULL,
        known_at TEXT NOT NULL,
        value TEXT,
        z_score TEXT,
        percentile TEXT,
        direction TEXT CHECK(direction IN ('up', 'down', 'flat', 'unknown')),
        sample_size INTEGER NOT NULL CHECK(sample_size >= 0),
        status TEXT NOT NULL CHECK(status IN ('ready', 'unverified', 'incomplete', 'stale', 'blocked', 'unknown')),
        inputs_hash TEXT NOT NULL,
        transform_version TEXT NOT NULL,
        missing_json TEXT NOT NULL,
        PRIMARY KEY(feature_id, as_of, known_at)
    );
    """,
    "INSERT INTO analysis_features SELECT * FROM analysis_features_v5;",
    "DROP TABLE analysis_features_v5;",
    "ALTER TABLE analysis_composite_values RENAME TO analysis_composite_values_v5;",
    """
    CREATE TABLE IF NOT EXISTS analysis_composite_values (
        composite_id TEXT NOT NULL REFERENCES analysis_composites(composite_id),
        as_of TEXT NOT NULL,
        known_at TEXT NOT NULL,
        value TEXT,
        status TEXT NOT NULL CHECK(status IN ('ready', 'unverified', 'incomplete', 'stale', 'blocked', 'unknown')),
        contribution_json TEXT NOT NULL,
        missing_json TEXT NOT NULL,
        renormalized_weights_json TEXT,
        inputs_hash TEXT NOT NULL,
        PRIMARY KEY(composite_id, as_of, known_at)
    );
    """,
    "INSERT INTO analysis_composite_values SELECT * FROM analysis_composite_values_v5;",
    "DROP TABLE analysis_composite_values_v5;",
    "CREATE INDEX idx_analysis_features_as_of ON analysis_features(as_of, known_at);",
    """
    CREATE TABLE IF NOT EXISTS analysis_call_history (
        id INTEGER PRIMARY KEY,
        call_id TEXT NOT NULL REFERENCES analysis_calls(call_id),
        effective_at TEXT NOT NULL,
        status TEXT NOT NULL,
        review_at TEXT
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_call_history_time ON analysis_call_history(call_id, effective_at, id);",
    "CREATE TABLE IF NOT EXISTS rule_activations "
    "(id INTEGER PRIMARY KEY, scope TEXT NOT NULL, rule_id TEXT, activated_at TEXT NOT NULL);",
    "CREATE INDEX IF NOT EXISTS idx_rule_activations ON rule_activations(scope, activated_at);",
    """
    INSERT INTO rule_activations(scope, rule_id, activated_at)
    SELECT a.scope, a.rule_id, a.activated_at FROM active_rules a
    WHERE NOT EXISTS (SELECT 1 FROM rule_activations h WHERE h.scope = a.scope
                      AND h.rule_id = a.rule_id AND h.activated_at = a.activated_at);
    """,
    """
    CREATE TRIGGER IF NOT EXISTS record_rule_insert AFTER INSERT ON active_rules BEGIN
        INSERT INTO rule_activations(scope, rule_id, activated_at)
        VALUES(NEW.scope, NEW.rule_id, NEW.activated_at);
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS record_rule_update AFTER UPDATE OF rule_id, activated_at ON active_rules BEGIN
        INSERT INTO rule_activations(scope, rule_id, activated_at)
        VALUES(NEW.scope, NEW.rule_id, NEW.activated_at);
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS record_rule_delete AFTER DELETE ON active_rules BEGIN
        INSERT INTO rule_activations(scope, rule_id, activated_at)
        VALUES(OLD.scope, NULL, strftime('%Y-%m-%dT%H:%M:%fZ','now'));
    END;
    """,
    "CREATE TABLE IF NOT EXISTS analysis_sector_state_history AS SELECT * FROM analysis_sector_states WHERE 0;",
    "CREATE INDEX IF NOT EXISTS idx_sector_state_history ON analysis_sector_state_history(sector_id, as_of, known_at);",
    """
    CREATE TRIGGER IF NOT EXISTS archive_sector_state BEFORE UPDATE ON analysis_sector_states BEGIN
        INSERT INTO analysis_sector_state_history SELECT * FROM analysis_sector_states
        WHERE sector_id = OLD.sector_id AND as_of = OLD.as_of;
    END;
    """,
)


def v6_checksum() -> str:
    return sha256_bytes("\n".join(statement.strip() for statement in V6_STATEMENTS).encode("utf-8"))


def _backfill_cockpit_history(conn: sqlite3.Connection) -> None:
    from .cockpit_history import initialize_call_history

    initialize_call_history(conn)


def _database_file(conn: sqlite3.Connection) -> Path | None:
    rows = conn.execute("PRAGMA database_list").fetchall()
    main = next((row for row in rows if row[1] == "main"), None)
    if main is None or not main[2]:
        return None
    return Path(main[2]).expanduser().resolve()


def database_lock_path(conn: sqlite3.Connection) -> Path:
    database_path = _database_file(conn)
    if database_path is None:
        raise ValueError("operation requires a file-backed database for process locking")
    return database_path.with_name(f"{database_path.name}.lock")


def account_reference(account_id: str) -> str:
    """Opaque account reference used in URLs and API responses."""
    return f"acc_{sha256(account_id.encode('utf-8')).hexdigest()[:8]}"


def backup_database_file(database_path: Path, backup_path: Path) -> None:
    """Snapshot via the SQLite backup API; never copy a live WAL main file."""
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    import os

    os.close(os.open(backup_path, os.O_EXCL | os.O_CREAT | os.O_WRONLY, 0o600))
    source = sqlite3.connect(database_path)
    try:
        destination = sqlite3.connect(backup_path)
        try:
            source.backup(destination)
        finally:
            destination.close()
    finally:
        source.close()


def _utc_now_text() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _integrity_ok(conn: sqlite3.Connection) -> bool:
    return conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def _migration_steps() -> tuple[dict[str, object], ...]:
    """Ordered, idempotent schema steps; each commits (DDL + data + version
    stamp) atomically so an interrupted migration retries safely."""

    from . import research_schema as v7
    from . import broker_schema as v8

    def backfill_account_refs(conn: sqlite3.Connection) -> None:
        for row in conn.execute(
            "SELECT account_id FROM accounts WHERE account_ref IS NULL"
        ).fetchall():
            conn.execute(
                "UPDATE accounts SET account_ref = ? WHERE account_id = ? "
                "AND account_ref IS NULL",
                (account_reference(row["account_id"]), row["account_id"]),
            )

    return (
        {
            "version": 3,
            "description": "web application layer",
            "statements": V3_STATEMENTS,
            "columns": V3_COLUMN_INCREMENTS,
            "extra_ddl": ("CREATE UNIQUE INDEX IF NOT EXISTS idx_accounts_ref ON accounts(account_ref)",),
            "post": backfill_account_refs,
            "checksum": v3_checksum,
        },
        {
            "version": 4,
            "description": "decision support analysis layer",
            "statements": V4_STATEMENTS,
            "columns": (),
            "extra_ddl": (),
            "post": None,
            "checksum": v4_checksum,
        },
        {
            "version": 5,
            "description": "macro analysis engine",
            "statements": V5_STATEMENTS,
            "columns": (),
            "extra_ddl": (),
            "post": None,
            "checksum": v5_checksum,
        },
        {
            "version": 6,
            "description": "point-in-time cockpit history",
            "statements": V6_STATEMENTS,
            "columns": (),
            "extra_ddl": (),
            "post": _backfill_cockpit_history,
            "checksum": v6_checksum,
        },
        dict(
            version=7,
            description="company research, evidence and immutable reviews",
            statements=v7.DDL,
            columns=v7.COLUMNS,
            extra_ddl=v7.TRIGGERS,
            post=v7.migrate,
            checksum=v7.checksum,
        ),
        dict(
            version=8,
            description="immutable native-currency broker statements",
            statements=v8.DDL,
            columns=(),
            extra_ddl=v8.TRIGGERS,
            post=None,
            checksum=v8.checksum,
        ),
    )


def _applied_versions(conn: sqlite3.Connection) -> set[int]:
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
    ).fetchone()
    if exists is None:
        return set()
    return {
        int(row["version"])
        for row in conn.execute("SELECT version FROM schema_migrations")
    }


def first_pending_version(conn: sqlite3.Connection) -> int | None:
    applied = _applied_versions(conn)
    for step in _migration_steps():
        if step["version"] not in applied:
            return int(step["version"])
    return None


def _migrate_to_latest(conn: sqlite3.Connection) -> None:
    """Apply every registered schema step that has not run yet."""
    applied = _applied_versions(conn)
    for step in _migration_steps():
        version = int(step["version"])
        if version in applied:
            continue
        conn.execute("BEGIN IMMEDIATE")
        try:
            for statement in step["statements"]:  # type: ignore[union-attr]
                conn.execute(statement)
            for table, column, ddl in step["columns"]:  # type: ignore[union-attr]
                if column not in _column_names(conn, table):
                    conn.execute(ddl)
            for ddl in step["extra_ddl"]:  # type: ignore[union-attr]
                conn.execute(ddl)
            post = step["post"]
            if post is not None:
                post(conn)  # type: ignore[misc]
            conn.execute(
                "INSERT INTO schema_migrations(version, description, checksum, applied_at) "
                "VALUES(?, ?, ?, ?) "
                "ON CONFLICT(version) DO UPDATE SET applied_at = excluded.applied_at",
                (version, step["description"], step["checksum"](), _utc_now_text()),
            )
            conn.execute(
                "INSERT INTO schema_meta(key, value) VALUES('schema_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(version),),
            )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise


@contextmanager
def import_transaction(conn: sqlite3.Connection, *, manage_transaction: bool) -> Iterator[None]:
    """Roll back a failed import without ending a caller-owned transaction."""
    if manage_transaction:
        with conn:
            yield
        return

    if not conn.in_transaction:
        raise RuntimeError("import requires an active caller transaction")
    conn.execute("SAVEPOINT ledger_import")
    try:
        yield
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK TO ledger_import")
            conn.execute("RELEASE ledger_import")
        raise
    else:
        conn.execute("RELEASE ledger_import")


def connect(path: Path | str) -> sqlite3.Connection:
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def _schema_version(conn: sqlite3.Connection) -> str | None:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'schema_meta'"
    ).fetchone()
    if row is None:
        return None
    row = conn.execute(
        "SELECT value FROM schema_meta WHERE key = 'schema_version'"
    ).fetchone()
    return None if row is None else row["value"]


def _column_names(conn: sqlite3.Connection, table_name: str) -> set[str]:
    return {
        row["name"]
        for row in conn.execute(f"PRAGMA table_info({table_name})")
    }


def _column_info(conn: sqlite3.Connection, table_name: str) -> dict[str, sqlite3.Row]:
    return {row["name"]: row for row in conn.execute(f"PRAGMA table_info({table_name})")}


def initialize(conn: sqlite3.Connection, *, originals: Path | None = None) -> None:
    current = _schema_version(conn)
    if current is not None and current not in LEGACY_SCHEMA_VERSIONS | {SCHEMA_VERSION}:
        raise ValueError(f"unsupported schema_version: {current}")
    tables = {
        row["name"]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    alters: list[str] = []
    pre_schema: list[str] = []
    post_schema: list[str] = []
    comparison_post_schema: list[str] = []
    active_slot_backfill: list[str] = []
    if "import_batches" in tables and "source_kind" not in _column_names(
        conn, "import_batches"
    ):
        alters.append(
            "ALTER TABLE import_batches ADD COLUMN source_kind "
            "TEXT NOT NULL DEFAULT 'trades';"
        )
    if "account_snapshots" in tables:
        snapshot_columns = _column_names(conn, "account_snapshots")
        if "verification_status" not in snapshot_columns:
            alters.append(
                "ALTER TABLE account_snapshots ADD COLUMN verification_status "
                "TEXT NOT NULL DEFAULT 'unverified' "
                "CHECK(verification_status IN ('verified', 'unverified'));"
            )
        if "verification_reasons_json" not in snapshot_columns:
            alters.append(
                "ALTER TABLE account_snapshots ADD COLUMN verification_reasons_json "
                "TEXT NOT NULL DEFAULT '[\"legacy_snapshot_verification_unavailable\"]';"
            )
        if "reconciliation_tolerance" not in snapshot_columns:
            alters.append(
                "ALTER TABLE account_snapshots ADD COLUMN reconciliation_tolerance "
                "TEXT NOT NULL DEFAULT '1.00';"
            )
    if "decision_snapshots" in tables:
        decision_snapshot_columns = _column_info(conn, "decision_snapshots")
        available_at = decision_snapshot_columns.get("available_at")
        if available_at is None:
            alters.extend((
                "ALTER TABLE decision_snapshots ADD COLUMN available_at TEXT NOT NULL "
                "DEFAULT '9999-12-31T23:59:59+00:00';",
                "UPDATE decision_snapshots SET verification_status = 'unverified' "
                "WHERE available_at = '9999-12-31T23:59:59+00:00';",
            ))
        elif not available_at["notnull"]:
            pre_schema.append("ALTER TABLE decision_snapshots RENAME TO decision_snapshots_legacy_nullable;")
            post_schema.extend((
                "INSERT INTO decision_snapshots(snapshot_id, as_of_date, available_at, scope_type, scope_id, "
                "signal_type, payload_json, verification_status, source) "
                "SELECT snapshot_id, as_of_date, "
                "CASE WHEN available_at IS NULL OR available_at = '9999-12-31T23:59:59+00:00' "
                "THEN '9999-12-31T23:59:59+00:00' ELSE available_at END, "
                "scope_type, scope_id, signal_type, payload_json, "
                "CASE WHEN available_at IS NULL OR available_at = '9999-12-31T23:59:59+00:00' "
                "THEN 'unverified' ELSE verification_status END, source "
                "FROM decision_snapshots_legacy_nullable;",
                "DROP TABLE decision_snapshots_legacy_nullable;",
            ))
    if "decision_active_slots" not in tables:
        active_slot_backfill.append(
            "INSERT INTO decision_active_slots(as_of_date, track, batch_id) "
            "SELECT DISTINCT batch.as_of_date, order_row.track, batch.batch_id "
            "FROM decision_batches AS batch JOIN decision_orders AS order_row USING(batch_id) "
            "WHERE batch.status = 'ready';"
        )
    if "universe_members" in tables and "name" not in _column_names(
        conn, "universe_members"
    ):
        alters.extend((
            "ALTER TABLE universe_members ADD COLUMN name TEXT NOT NULL DEFAULT '';",
            "UPDATE universe_members SET name = COALESCE((SELECT instruments.name "
            "FROM instruments WHERE instruments.symbol = universe_members.symbol), name);",
        ))
    legacy_comparison_labels = False
    if "comparison_runs" in tables:
        comparison_runs_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'comparison_runs'"
        ).fetchone()["sql"]
        legacy_comparison_labels = "in_sample" in comparison_runs_sql or "out_of_sample" in comparison_runs_sql
    if "comparison_daily_portfolios" in tables and not legacy_comparison_labels:
        daily_columns = _column_info(conn, "comparison_daily_portfolios")
        if daily_columns["market_value"]["notnull"] or daily_columns["net_asset"]["notnull"]:
            pre_schema.append(
                "ALTER TABLE comparison_daily_portfolios RENAME TO comparison_daily_portfolios_legacy_nonnull;"
            )
            comparison_post_schema.extend((
                "INSERT INTO comparison_daily_portfolios(run_id, track, trade_date, cash, debt, market_value, "
                "net_asset, external_flow, drawdown, complete, missing_data_json) "
                "SELECT run_id, track, trade_date, cash, debt, market_value, net_asset, external_flow, "
                "drawdown, complete, missing_data_json FROM comparison_daily_portfolios_legacy_nonnull;",
                "DROP TABLE comparison_daily_portfolios_legacy_nonnull;",
            ))
    if legacy_comparison_labels:
        dependent_tables = (
            "comparison_events", "comparison_daily_portfolios",
            "comparison_daily_positions", "weekly_scorecards",
        )
        for table_name in dependent_tables:
            if table_name in tables:
                pre_schema.append(f"ALTER TABLE {table_name} RENAME TO {table_name}_legacy_labels;")
        pre_schema.append("ALTER TABLE comparison_runs RENAME TO comparison_runs_legacy_labels;")
        comparison_post_schema.append(
            "INSERT INTO comparison_runs(run_id, account_id, date_from, date_to, opening_snapshot_date, "
            "opening_state_json, opening_state_sha256, universe_snapshot_id, rule_id, cost_model_json, "
            "input_sha256, sample_label, status, started_at, completed_at, error) "
            "SELECT run_id, account_id, date_from, date_to, opening_snapshot_date, opening_state_json, "
            "opening_state_sha256, universe_snapshot_id, rule_id, cost_model_json, input_sha256, "
            "CASE sample_label WHEN 'in_sample' THEN 'backfill_unverified' ELSE 'forward' END, "
            "status, started_at, completed_at, error FROM comparison_runs_legacy_labels;"
        )
        for table_name in dependent_tables:
            if table_name in tables:
                comparison_post_schema.append(
                    f"INSERT INTO {table_name} SELECT * FROM {table_name}_legacy_labels;"
                )
        for table_name in dependent_tables:
            if table_name in tables:
                comparison_post_schema.append(f"DROP TABLE {table_name}_legacy_labels;")
        comparison_post_schema.append("DROP TABLE comparison_runs_legacy_labels;")
    script = "\n".join((
        "BEGIN IMMEDIATE;",
        *pre_schema,
        BASE_SCHEMA_SQL,
        *alters,
        *post_schema,
        COMPARISON_SCHEMA_SQL,
        *comparison_post_schema,
        *active_slot_backfill,
        # NOTE: the schema_version stamp is written by the migration steps,
        # never here — re-running initialize on a current database must not
        # downgrade the recorded version.
        "COMMIT;",
    ))
    try:
        if current in LEGACY_SCHEMA_VERSIONS:
            with _legacy_migration_guard(conn, originals):
                conn.executescript(script)
                _migrate_to_latest(conn)
        else:
            conn.executescript(script)
            _migrate_to_latest(conn)
    except Exception:
        conn.rollback()
        raise


@contextmanager
def _legacy_migration_guard(conn: sqlite3.Connection, originals: Path | None = None) -> Iterator[None]:
    """Upgrade guard for file-backed databases below the current schema:
    verify integrity, snapshot with the SQLite backup API (named after the
    first pending step), and migrate under the write lock. The backup happens
    only when a migration is actually pending."""
    database_path = _database_file(conn)
    if database_path is None:
        yield
        return
    if not _integrity_ok(conn):
        raise ValueError("database integrity_check failed; refusing to migrate")
    with exclusive_lock(
        database_path.with_name(f"{database_path.name}.lock"),
        _LOCK_TIMEOUT_SECONDS,
    ):
        pending = first_pending_version(conn)
        if pending is not None:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            backup_path = (
                database_path.parent
                / "backups"
                / f"pre-v{pending}-{database_path.stem}-{stamp}.sqlite3"
            )
            if (pending, _schema_version(conn)) in {(7, "6"), (8, "7")}:
                from .research_recovery import bundle, inspect_store

                before = inspect_store(conn)
                if any(x["unknown"] for x in before["tables"].values()):
                    raise ValueError("unknown legacy research schema")
                root = backup_path.with_suffix(".bundle")
                bundle(database_path, root, backup_database_file, originals)
                # Adopt originals resolved from an external legacy archive.
                from .research_store import archive, archive_original

                for source in (root / "snapshot.sqlite3.originals").iterdir():
                    archive_original(archive(conn), source.read_bytes(), "")
                # Keep the older pre-vN filename without copying a live database.
                backup_database_file(root / "snapshot.sqlite3", backup_path)
                if before != inspect_store(conn):
                    raise ValueError("database changed during preflight")
            else:
                backup_database_file(database_path, backup_path)
        yield


def validate_schema(conn: sqlite3.Connection, *, expected_version: str = SCHEMA_VERSION) -> list[str]:
    problems: list[str] = []
    tables = {
        row["name"]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    missing = sorted(REQUIRED_TABLES - tables)
    if missing:
        problems.append(f"missing tables: {', '.join(missing)}")
    if "schema_meta" in tables:
        row = conn.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()
        if row is None:
            problems.append("missing schema_version")
        elif row["value"] != expected_version:
            problems.append(
                f"unsupported schema_version: {row['value']} (expected {expected_version})"
            )
    if not problems:
        from .research_schema import structural

        problems.extend(structural(conn))
        if expected_version == "8":
            from .broker_schema import validate
            try:
                validate(conn)
            except (ValueError, sqlite3.DatabaseError):
                problems.append("v8 broker schema mismatch")
    return problems
