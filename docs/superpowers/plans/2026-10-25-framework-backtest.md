# Framework Backtest Implementation Plan

> **For agentic workers:** Execute this plan task by task. Keep the worktree changes scoped to the framework backtest and preserve unrelated user changes.

**Goal:** Deliver a deterministic first-pass backtest that can validate the investment framework on synthetic point-in-time data, audit readiness of the private ledger, and record data/rule/execution gaps without fabricating a real-market performance conclusion.

**Architecture:** Add a small, dependency-free backtest module with explicit immutable input models, readiness checks, daily strategy arms, position-cap enforcement, next-session execution, portfolio metrics, and issue records. Keep the existing account replay engine unchanged; add a read-only private-ledger audit adapter and a CLI command that writes reports to an ignored/private output directory.

**Tech Stack:** Python 3.11, standard library (`dataclasses`, `csv`, `sqlite3`, `json`, `statistics`), `unittest`, existing CLI and SQLite schema.

**Spec:** `docs/superpowers/specs/2026-10-25-framework-backtest-design.md`

## Global Constraints

- Never use current valuation/classification data as historical data.
- A backtest run must fail closed when a required point-in-time input is missing.
- Separate process quality, rule compliance, and P&L; never use P&L alone to mutate rules.
- Use `Decimal` for money, prices, quantities, weights, and costs.
- Do not read or write the private database during unit tests.
- Do not commit private account identifiers, symbols, raw trades, balances, or generated private reports.
- Preserve unrelated dirty files already present in the worktree.

## Review Focus

- Point-in-time leakage and survivorship bias.
- T+1, limit-up/limit-down, suspension, cash, and cost handling.
- Single-stock, industry, chain, and profit-driver caps, including the 30% normal versus 35% absolute distinction.
- Determinism, run manifests, and issue evidence.
- False positives in the “full framework” label when data is incomplete.

## Task 1: Define models, issue taxonomy, and readiness audit

**Files:** `tests/test_backtest.py`, `src/investment_ledger/backtest.py`

1. Write failing tests for issue codes, point-in-time readiness, rule conflict detection, and deterministic manifest hashing.
2. Run the focused tests and confirm they fail for missing `backtest` APIs.
3. Implement immutable data models for bars, fundamentals/valuation observations, classifications, macro observations, strategy config, issue records, and run manifests.
4. Implement `audit_inputs()` that reports missing point-in-time classification, valuation, macro, and survivorship evidence instead of silently filling values.
5. Implement `validate_rules()` and emit `RULE_CONFIG_CONFLICT` when the normal profit-driver limit is not below the absolute limit or when config contradicts the framework contract.
6. Run focused tests to green.

## Task 2: Implement execution and portfolio constraints

**Files:** `tests/test_backtest.py`, `src/investment_ledger/backtest.py`

1. Add failing tests for D signal to D+1 open execution, slippage/commission/stamp duty, T+1 sell blocking, limit locks, suspension, insufficient cash, and target-weight caps.
2. Implement a deterministic execution model and daily portfolio ledger.
3. Implement independent exposure aggregation for stock, industry, chain, and profit driver.
4. Enforce the minimum of stock/type/portfolio/R-budget/permission capacity and record `RULE_VIOLATION` rather than allowing an invalid fill.
5. Run focused tests to green.

## Task 3: Implement strategy arms and walk-forward runner

**Files:** `tests/test_backtest.py`, `src/investment_ledger/backtest.py`

1. Add failing tests that prove B0/B1/B2/B3/B4/FULL use the same calendar and execution model while changing only their allowed signal inputs.
2. Implement deterministic synthetic signal functions: baseline, equal-weight, trend, valuation, macro, and full-gated selection.
3. Implement rolling in-sample/out-of-sample windows and freeze each run manifest.
4. Produce daily NAV, trades, exposure, drawdown, and issue rows for every arm.
5. Run focused tests to green.

## Task 4: Metrics, comparison, and report output

**Files:** `tests/test_backtest.py`, `src/investment_ledger/backtest.py`, `src/investment_ledger/backtest_reports.py`

1. Add failing tests for annualized return, maximum drawdown, drawdown duration, Sharpe/Sortino with zero-volatility handling, turnover, cost ratio, and module-ablation comparison.
2. Implement metrics with explicit insufficient-sample statuses.
3. Implement comparison output that distinguishes performance, risk, process violations, and data issues.
4. Write JSON and Markdown reports with run ID, manifest hash, data readiness, strategy results, and issue summary.
5. Run focused tests to green.

## Task 5: Private-ledger audit and CLI integration

**Files:** `tests/test_cli.py`, `src/investment_ledger/cli.py`, `src/investment_ledger/backtest.py`, `scripts/run_framework_backtest.py`, `docs/backtest-issues.md`

1. Add failing CLI tests for a synthetic run and a read-only private-ledger audit.
2. Implement `backtest` CLI subcommands for synthetic validation and private-ledger readiness audit. The private mode must open SQLite read-only and write only aggregate findings.
3. Run the actual private-ledger audit against `data/private/ledger.sqlite3` without exporting sensitive rows.
4. Record the observed generic blockers in `docs/backtest-issues.md`; store detailed private output only below `data/private/reports/`.
5. Run CLI tests to green.

## Task 6: Full verification and issue iteration

1. Run the synthetic framework backtest and inspect its JSON/Markdown output.
2. Run the private account replay audit and compare its findings with the backtest readiness audit.
3. Fix any reproducibility, constraint, privacy, or reporting defects found in the first run.
4. Run the full test suite, repository checks, demo, and `git diff --check`.
5. Commit only the backtest implementation, tests, generic docs, and related config owned by this task. Do not commit private reports or unrelated worktree changes.

## Acceptance Criteria

- Synthetic FULL run is reproducible and has zero point-in-time leakage and zero hard-cap violations.
- Missing historical inputs create explicit issue records and prevent a false “validated” status.
- Private-ledger audit completes read-only and states why a real full-framework market backtest is or is not available.
- Reports separate P&L, risk, process, data quality, and rule configuration findings.
- Existing tests and demo remain green.
