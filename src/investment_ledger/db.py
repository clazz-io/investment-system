from __future__ import annotations

import sqlite3
from pathlib import Path


SCHEMA_VERSION = "2"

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


def connect(path: Path | str) -> sqlite3.Connection:
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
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


def initialize(conn: sqlite3.Connection) -> None:
    current = _schema_version(conn)
    if current not in {None, "1", SCHEMA_VERSION}:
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
        f"INSERT INTO schema_meta(key, value) VALUES('schema_version', '{SCHEMA_VERSION}') "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value;",
        "COMMIT;",
    ))
    try:
        conn.executescript(script)
    except Exception:
        conn.rollback()
        raise


def validate_schema(conn: sqlite3.Connection) -> list[str]:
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
        elif row["value"] != SCHEMA_VERSION:
            problems.append(
                f"unsupported schema_version: {row['value']} (expected {SCHEMA_VERSION})"
            )
    return problems
