# Macroeconomic Analysis Engine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Implement a point-in-time, replayable macroeconomic and microeconomic transmission engine for A-share analysis, with China macro, U.S. Treasury/global liquidity, commodities, policy events, market-specific pricing mechanisms, company evidence, and out-of-sample validation.

**Architecture:** Add a versioned macro data layer above the existing ledger and sector-state P0. Immutable series observations are queried by known_at <= as_of, then transformed into features and composites, classified into China/global/market states, passed through versioned transmission edges, and joined with industry/company evidence. CLI and Web consume application-layer DTOs; no adapter may duplicate domain calculations, and no macro output may grant trading permission or loosen risk limits.

**Tech Stack:** Python 3.11-3.13, SQLite, standard library runtime, JSON configuration, existing argparse CLI, existing optional FastAPI Web extra, unittest, deterministic synthetic fixtures. No new core runtime dependency and no live market-data dependency in the first implementation.

**Spec:** docs/superpowers/specs/2026-10-24-macro-economic-engine-design.md

## Global Constraints

- First-stage market scope is A-share equities plus China macro, Federal Reserve/U.S. Treasury, DXY/global dollar liquidity, and core oil/copper/gold series.
- Historical queries must enforce known_at <= as_of; later revisions must never leak into an earlier replay.
- Raw observations are append-only and retain source, publication time, knowledge time, revision, verification status, and content hash.
- Missing, stale, unverified, conflicting, or insufficient data must remain explicit; no missing value may be filled with zero.
- The engine distinguishes facts, transforms, states, hypotheses, empirical rules, and decisions.
- A transmission edge without out-of-sample validation is economic_hypothesis, not a verified law.
- A-share and U.S. market-mechanism states use different configured inputs and weights.
- Macro, sector, or company output may tighten confidence or block a conclusion, but must not loosen existing account, single-stock, industry, chain, earnings-driver, or red-light limits.
- Core runtime remains dependency-free; data providers are replaceable adapters and are not required for tests.
- Do not implement live Level-2, broker orders, automatic rebalancing, black-box machine learning, or uncalibrated probabilities.
- Preserve existing uncommitted user changes; stage only files belonging to the current task when committing.
- Never commit real broker CSVs, private databases, account screenshots, secrets, generated reports, or absolute home paths.

## Review Focus

- A revised CPI or U.S. Treasury observation must be selected by known_at, not by the latest database row; Task 2 pins revision and future-leak behavior.
- A malformed timezone, publication timestamp after knowledge timestamp, duplicate source record, or invalid unit must fail with a stable validation error; Tasks 1-2 pin these inputs.
- A composite with missing components must be incomplete unless explicit renormalization is configured and recorded; Task 3 pins both policies and contributions.
- A rising 10Y yield must not receive one universal interpretation: Task 4 pins separate nominal, real-yield, curve, dollar, and credit components; Task 5 pins conditional market/regime edges.
- A macro state or policy announcement must not create an allowed order or bypass risk limits; Tasks 5-7 pin the decision-boundary tests.

## Existing Baseline And File Boundaries

The current checkout already contains uncommitted base work for schema v4, application services, data health, read models, sector analysis, and read-only Web. That work is preserved and is treated as the integration baseline. The plan adds focused modules rather than rewriting those files wholesale.

| Responsibility | Planned location |
|---|---|
| Versioned indicator definitions | config/macro-indicators-v1.json |
| Transform and state rule definitions | config/macro-rules-v1.json, config/macro-transmission-v1.json |
| Schema v5 migration | src/investment_ledger/db.py |
| Immutable series and observation value objects | src/investment_ledger/macro_models.py |
| Byte/CSV ingestion and as-of repository | src/investment_ledger/macro_data.py |
| Transforms, features, and composites | src/investment_ledger/macro_features.py |
| China/global/market state machines | src/investment_ledger/macro_states.py |
| Policy events and transmission edges | src/investment_ledger/macro_transmission.py |
| Company exposure and price-implied context | src/investment_ledger/micro_context.py |
| Macro use cases | src/investment_ledger/app/commands/macro.py |
| Macro read models | src/investment_ledger/app/queries/macro.py |
| Macro CLI adapters | src/investment_ledger/cli.py |
| Macro Web read endpoints | src/investment_ledger/web/app.py |
| Replay and evaluation | src/investment_ledger/macro_evaluation.py |
| Focused tests | tests/test_macro_*.py, tests/test_db_v5.py, tests/test_macro_web.py |

## Task 1: Indicator Registry And Schema v5

Files:
- Create config/macro-indicators-v1.json
- Create src/investment_ledger/macro_models.py
- Modify src/investment_ledger/db.py with SCHEMA_VERSION = "5", V5_STATEMENTS, V5_COLUMN_INCREMENTS, checksum and migration wiring
- Create tests/test_macro_models.py
- Create tests/test_db_v5.py

Interfaces:
- Consumes: existing schema v4 and analysis_* conventions.
- Produces: IndicatorDefinition, Observation, Release, load_indicator_registry(path=None), indicator_definition(registry, series_id), canonical_observation_hash(payload), and schema tables consumed by Tasks 2-8.

- [ ] Step 1: Write the failing registry tests

Add tests that load the checked-in registry and assert the required first-stage IDs exist, including CN_CPI_HEADLINE, CN_PPI, CN_SOCIAL_FINANCING, US_FED_FUNDS, US_10Y, US_10Y_REAL_YIELD, US_2S10S, US_DXY, US_HY_OAS, WTI_CRUDE, COPPER, and GOLD. Assert every definition has category, frequency, unit, source, revision policy, and a deterministic definition hash.

~~~python
registry = load_indicator_registry(PROFILE_PATH)
definition = indicator_definition(registry, "US_10Y")
self.assertEqual("market", definition.category)
self.assertEqual("percent", definition.unit)
self.assertEqual(64, len(registry.content_sha256))
~~~

- [ ] Step 2: Run the focused tests and observe RED

Run:

~~~bash
.venv/bin/python -m unittest tests.test_macro_models -v
~~~

Expected: collection or import failure because the macro registry module and configuration do not exist.

- [ ] Step 3: Add the registry and schema

Define frozen dataclasses with JSON-safe to_dict() methods. Add schema v5 tables:

~~~text
analysis_series
analysis_observations
analysis_releases
analysis_transforms
analysis_features
analysis_composites
analysis_composite_values
analysis_policy_events
analysis_transmission_edges
analysis_scenarios
analysis_instrument_exposures
analysis_rule_evaluations
~~~

The database constraints must enforce nonempty IDs, supported status enums, unique (series_id, period_end, revision, source_record_id), and decimal values stored as text. Add indexes for (series_id, known_at), (series_id, period_end), (category, scope_id), and (as_of, known_at).

The migration must create a pre-v5 SQLite backup before applying pending v5 statements, record a checksum in schema_migrations, and be idempotent on repeated initialize() calls.

- [ ] Step 4: Run focused registry and migration tests

Run:

~~~bash
.venv/bin/python -m unittest tests.test_macro_models tests.test_db_v5 -v
~~~

Expected: registry structure, duplicate IDs, invalid units/statuses, v4-to-v5 migration, backup creation, and repeated initialization pass.

- [ ] Step 5: Commit the task

~~~bash
git add config/macro-indicators-v1.json src/investment_ledger/macro_models.py src/investment_ledger/db.py tests/test_macro_models.py tests/test_db_v5.py
git commit -m "feat: add macro indicator registry and schema v5"
~~~

## Task 2: Point-In-Time Ingestion And As-Of Repository

Files:
- Create src/investment_ledger/macro_data.py
- Create src/investment_ledger/app/commands/macro.py with ingestion and release commands
- Modify src/investment_ledger/app/errors.py only for stable macro validation codes if needed
- Create tests/test_macro_data.py
- Modify tests/test_app.py with macro command cases

Interfaces:
- Consumes: Task 1 registry and v5 tables, existing Clock, Actor, write_unit, and audit chain.
- Produces: ingest_observations(conn, clock, actor, series_id, records, request_id=None), ingest_releases(...), latest_known(conn, series_id, as_of), series_as_of(conn, series_id, as_of), and byte-based CSV parsing with no client filesystem path persisted.

- [ ] Step 1: Write the failing point-in-time tests

Add tests for:

~~~python
records = [
    {"period_end": "2026-09-30", "revision": 0, "value": "2.1",
     "published_at": "2026-10-15T09:30:00+08:00",
     "known_at": "2026-10-15T09:31:00+08:00", "source_record_id": "cpi-202609-v0"},
    {"period_end": "2026-09-30", "revision": 1, "value": "2.2",
     "published_at": "2026-11-15T09:30:00+08:00",
     "known_at": "2026-11-15T09:31:00+08:00", "source_record_id": "cpi-202609-v1"},
]
self.assertEqual("2.1", latest_known(conn, "CN_CPI_HEADLINE", "2026-10-20")[0].value)
self.assertEqual("2.2", latest_known(conn, "CN_CPI_HEADLINE", "2026-11-20")[0].value)
~~~

Also test that published_at > known_at, naive timestamps, invalid decimal values, invalid units, unknown series, duplicate source records, future known_at, and non-UTF-8 CSV all fail with structured validation errors. Assert the audit entry contains only logical source metadata.

- [ ] Step 2: Run tests and observe RED

~~~bash
.venv/bin/python -m unittest tests.test_macro_data -v
~~~

Expected: missing module/function failures.

- [ ] Step 3: Implement immutable ingestion and queries

Normalize timestamps to ISO-8601 with offsets, validate the definition's unit and frequency, compute a content hash, and insert with an idempotency key based on (series_id, period_end, revision, source_record_id, content_hash). Never update an existing observation. latest_known must group by period_end and choose the highest revision visible at as_of.

The application command accepts bytes and a logical source_name; it must call write_unit, append an audit entry in the same transaction, and return a structured result with inserted count, duplicate count, and content hash.

- [ ] Step 4: Run focused and full tests

~~~bash
.venv/bin/python -m unittest tests.test_macro_data tests.test_app -v
.venv/bin/python -m unittest discover -s tests -q
~~~

Expected: all macro ingestion tests pass and the pre-existing suite remains green.

- [ ] Step 5: Commit the task

~~~bash
git add src/investment_ledger/macro_data.py src/investment_ledger/app/commands/macro.py src/investment_ledger/app/errors.py tests/test_macro_data.py tests/test_app.py
git commit -m "feat: add point-in-time macro data ingestion"
~~~

## Task 3: Transform, Feature And Composite Engine

Files:
- Create config/macro-rules-v1.json
- Create src/investment_ledger/macro_features.py
- Create tests/test_macro_features.py

Interfaces:
- Consumes: Task 1 definitions and Task 2 latest_known/series_as_of.
- Produces: compute_transform(conn, transform_id, as_of, known_at), compute_feature(conn, feature_id, as_of, known_at), compute_composite(conn, composite_id, as_of, known_at), and contribution/status DTOs.

- [ ] Step 1: Write the failing transform tests

Use synthetic observations to pin exact behavior for:

~~~python
self.assertEqual("10.0", compute_transform(conn, "spread:US_10Y:US_2Y", "2026-10-20", known_at).value)
self.assertEqual("ready", compute_feature(conn, "US_10Y_2S10S", "2026-10-20", known_at).status)
~~~

Cover level, yoy, mom, qoq, spread, ratio, real, rolling z-score, rolling percentile, and diffusion. Assert insufficient sample size is incomplete, not zero.

- [ ] Step 2: Run focused tests and observe RED

~~~bash
.venv/bin/python -m unittest tests.test_macro_features -v
~~~

Expected: missing module/function failure.

- [ ] Step 3: Implement deterministic transforms and composite policies

Implement Decimal arithmetic, explicit windows, minimum sample sizes, direction mapping, and status propagation. missing_policy=fail returns incomplete; missing_policy=renormalize returns ready only with an explicit renormalized_weights field and a contribution record. Persist feature snapshots with inputs_hash, rule version, known_at, and status.

- [ ] Step 4: Run tests and inspect contribution conservation

~~~bash
.venv/bin/python -m unittest tests.test_macro_features -v
~~~

Assert that ready composite contributions sum to the reported value within Decimal precision, and that any omitted input appears in missing_json.

- [ ] Step 5: Commit the task

~~~bash
git add config/macro-rules-v1.json src/investment_ledger/macro_features.py tests/test_macro_features.py
git commit -m "feat: add macro transforms and composites"
~~~

## Task 4: China, Global Rates And Market-Mechanism State Machines

Files:
- Modify config/macro-rules-v1.json with state definitions and thresholds
- Create src/investment_ledger/macro_states.py
- Create tests/test_macro_states.py

Interfaces:
- Consumes: Task 3 features and composites.
- Produces: evaluate_china_state(conn, as_of, known_at), evaluate_global_rates_state(conn, as_of, known_at), evaluate_market_mechanism(conn, market, as_of, known_at), and immutable StateResult with axes, components, contributions, confidence, status, rule version, and inputs hash.

- [ ] Step 1: Write the failing state tests

Create deterministic synthetic regimes:

~~~python
result = evaluate_global_rates_state(conn, "2026-10-20", known_at)
self.assertEqual("rising", result.axes["real_yield"])
self.assertIn(result.status, {"ready", "unverified"})
~~~

Test recovery, overheating, stagflation, recession/deleveraging, easing/tightening, bull/bear steepening, missing critical input, and contradictory signals. Test that a rising nominal 10Y with falling real yield is not classified the same as rising nominal and rising real yield.

- [ ] Step 2: Run focused tests and observe RED

~~~bash
.venv/bin/python -m unittest tests.test_macro_states -v
~~~

Expected: missing module/function failure.

- [ ] Step 3: Implement separate state machines

Use configured thresholds and direction mappings, not hard-coded scattered constants. China state must keep growth, inflation, liquidity, and credit axes independent. Global state must keep Fed policy, curve, real yield, dollar liquidity, and credit stress independent. Market mechanism must use distinct A-share and U.S. input sets and output one of earnings_driven, rate_valuation_driven, policy_driven, liquidity_driven, theme_driven, crowding_driven, mixed, or unknown.

Persist each state in analysis_inference_runs or the existing state tables with as_of, known_at, model_version, inputs_hash, missing data, and contribution JSON. Never write a trading order or change risk limits.

- [ ] Step 4: Run focused and full tests

~~~bash
.venv/bin/python -m unittest tests.test_macro_states -v
.venv/bin/python -m unittest discover -s tests -q
~~~

- [ ] Step 5: Commit the task

~~~bash
git add config/macro-rules-v1.json src/investment_ledger/macro_states.py tests/test_macro_states.py
git commit -m "feat: add macro and global rates state machines"
~~~

## Task 5: Policy Events, Transmission Edges And Scenarios

Files:
- Create config/macro-transmission-v1.json
- Create src/investment_ledger/macro_transmission.py
- Create tests/test_macro_transmission.py

Interfaces:
- Consumes: Task 3 features, Task 4 states, existing sector/industry profile identifiers, and v5 policy/edge/scenario tables.
- Produces: record_policy_event, active_policy_events, evaluate_transmission, build_scenario, scenario_status, and deterministic transmission DTOs.

- [ ] Step 1: Write the failing transmission tests

Pin the conditional edge behavior:

~~~python
edge = evaluate_transmission(
    conn,
    source="US_10Y_REAL_YIELD",
    target="technology_growth_valuation_pressure",
    market="A_SHARE",
    as_of="2026-10-20",
)
self.assertIn(edge.status, {"hypothesis", "unverified", "ready"})
self.assertEqual("conditional", edge.sign)
~~~

Test policy lifecycle states, announcement versus implementation, duplicate policy events, decay, inapplicable market/regime, missing source feature, and a macro output attempting to change order permission. The last case must remain blocked by the existing decision/risk boundary.

- [ ] Step 2: Run focused tests and observe RED

~~~bash
.venv/bin/python -m unittest tests.test_macro_transmission -v
~~~

Expected: missing module/function failure.

- [ ] Step 3: Implement versioned policy and transmission logic

Policy events must require a source, known time, stage, and verification status. A formal implementation with operating evidence may raise confidence; an announcement alone may only be a catalyst. Transmission edges must check market, regime, lag window, source status, and validation status. Edges without out-of-sample validation remain economic_hypothesis.

Scenarios store trigger conditions, assumptions, transmission path, expected sector effects, company evidence to watch, and invalidation conditions. Scenario output is explanatory and cannot change decision_orders permissions.

- [ ] Step 4: Run tests and verify decision isolation

~~~bash
.venv/bin/python -m unittest tests.test_macro_transmission -v
~~~

Assert that the same scenario produces identical JSON and hash for identical inputs, and that risk/decision tables are unchanged after transmission evaluation.

- [ ] Step 5: Commit the task

~~~bash
git add config/macro-transmission-v1.json src/investment_ledger/macro_transmission.py tests/test_macro_transmission.py
git commit -m "feat: add policy and macro transmission engine"
~~~

## Task 6: Microeconomic Context, Exposures And Valuation Bridge

Files:
- Create src/investment_ledger/micro_context.py
- Create tests/test_micro_context.py
- Modify src/investment_ledger/industry_profiles.py only to expose compatible evidence/valuation metadata if a narrow adapter is required

Interfaces:
- Consumes: Task 3 features, Task 4 states, Task 5 transmission results, existing classifications, industry profiles, prices, and portfolio read models.
- Produces: record_instrument_exposure, company_macro_context, classify_price_driver, compute_price_implied_context, and a JSON-safe MicroContext.

- [ ] Step 1: Write the failing micro-context tests

Test technology-growth, cyclical-resource, bank, and consumer fixtures. Assert the context distinguishes revenue/price/volume/cost drivers, includes customer and trade-risk evidence, and preserves missing evidence as unverified. Test that compute_price_implied_context returns assumptions and ranges without a target-price authorization.

- [ ] Step 2: Run focused tests and observe RED

~~~bash
.venv/bin/python -m unittest tests.test_micro_context -v
~~~

Expected: missing module/function failure.

- [ ] Step 3: Implement evidence-only micro bridge

Expose the industry profile valuation candidates and required company evidence, join them with macro/sector transmission results, and label the market driver as earnings/rate/policy/liquidity/theme/crowding/mixed. Do not infer company growth from industry state; require company-level evidence. For export exposure above 20% or customer/supply-chain exposure to the U.S./Europe, emit the existing trade-friction risk fields and preserve existing position caps.

- [ ] Step 4: Run focused and full tests

~~~bash
.venv/bin/python -m unittest tests.test_micro_context -v
.venv/bin/python -m unittest discover -s tests -q
~~~

- [ ] Step 5: Commit the task

~~~bash
git add src/investment_ledger/micro_context.py tests/test_micro_context.py src/investment_ledger/industry_profiles.py
git commit -m "feat: add macro to microeconomic context bridge"
~~~

## Task 7: Application Services, CLI And Read-Only Web Contracts

Files:
- Modify src/investment_ledger/app/commands/macro.py
- Create src/investment_ledger/app/queries/macro.py
- Modify src/investment_ledger/cli.py
- Modify src/investment_ledger/web/app.py
- Create tests/test_macro_cli.py
- Create tests/test_macro_web.py

Interfaces:
- Consumes: Tasks 2-6 and existing Actor, Clock, DataHealthService, audit, and query-only connections.
- Produces: stable CLI commands and /api/v1/macro/* read endpoints returning the repository Decimal-string/date/time/error conventions.

- [ ] Step 1: Write failing adapter contract tests

Add CLI tests for:

~~~bash
ledger macro list --json
ledger macro latest --series US_10Y --as-of 2026-10-20 --json
ledger macro state --as-of 2026-10-20 --json
ledger macro transmission --market A_SHARE --as-of 2026-10-20 --json
~~~

Assert no database is created for invalid command syntax, JSON errors include stable code, Decimal values are strings, and stale/incomplete states are visible. Add Web tests for authentication, host allowlist, stable JSON, no raw account IDs, and read-only behavior.

- [ ] Step 2: Run adapter tests and observe RED

~~~bash
.venv/bin/python -m unittest tests.test_macro_cli tests.test_macro_web -v
~~~

Expected: parser/routes or module failures.

- [ ] Step 3: Implement thin adapters

CLI must call application commands/queries and not calculate macro states. Web must use query-only connections for GET routes and map domain errors to the existing problem response format. Add:

~~~text
GET /api/v1/macro/series
GET /api/v1/macro/series/{series_id}
GET /api/v1/macro/state
GET /api/v1/macro/transmission
GET /api/v1/macro/scenarios
~~~

Add only read endpoints in this task; ingestion continues through tested application commands/CLI until the write Web milestones are separately implemented. Do not expose source paths or private account IDs.

- [ ] Step 4: Run focused, full, and manual checks

~~~bash
.venv/bin/python -m unittest tests.test_macro_cli tests.test_macro_web -v
.venv/bin/python -m unittest discover -s tests -q
.venv/bin/ledger macro list --json
~~~

- [ ] Step 5: Commit the task

~~~bash
git add src/investment_ledger/app/commands/macro.py src/investment_ledger/app/queries/macro.py src/investment_ledger/cli.py src/investment_ledger/web/app.py tests/test_macro_cli.py tests/test_macro_web.py
git commit -m "feat: expose macro engine through application adapters"
~~~

## Task 8: Replay, Walk-Forward Evaluation And Rule Quality Reports

Files:
- Create src/investment_ledger/macro_evaluation.py
- Create tests/test_macro_evaluation.py
- Modify src/investment_ledger/app/queries/validation.py to include macro data-health checks
- Modify src/investment_ledger/app/queries/health.py to surface macro freshness/coverage

Interfaces:
- Consumes: all prior macro state, feature, edge, scenario, and micro-context outputs.
- Produces: replay_state(conn, model_id, as_of), walk_forward_rule(conn, rule_id, train_window, test_window), evaluate_rule_stability(...), and JSON-safe RuleQualityReport.

- [ ] Step 1: Write failing replay/evaluation tests

Create a synthetic dataset where a feature is visible only after a release date. Assert a replay before release cannot use it. Add a rule whose in-sample behavior is positive but out-of-sample behavior is negative and assert the report labels it unstable rather than successful. Add a simple baseline and ensure the report includes coverage, false positives, false negatives, and invalidation periods.

- [ ] Step 2: Run focused tests and observe RED

~~~bash
.venv/bin/python -m unittest tests.test_macro_evaluation -v
~~~

Expected: missing module/function failure.

- [ ] Step 3: Implement replay and quality metrics

Use the same latest_known path as production queries. Every evaluation must store rule version, train/test windows, inputs hash, sample counts, missing counts, and status. Do not report investment return as proof of economic truth; report state classification quality and directional rule stability separately. Extend data health with missing series, stale releases, insufficient samples, unknown sources, and replay-blocking conditions.

- [ ] Step 4: Run focused, full, and demo checks

~~~bash
.venv/bin/python -m unittest tests.test_macro_evaluation -v
.venv/bin/python -m unittest discover -s tests -q
.venv/bin/python scripts/demo.py
~~~

- [ ] Step 5: Commit the task

~~~bash
git add src/investment_ledger/macro_evaluation.py tests/test_macro_evaluation.py src/investment_ledger/app/queries/validation.py src/investment_ledger/app/queries/health.py
git commit -m "feat: add macro replay and rule evaluation"
~~~

## Task 9: Documentation, Config Validation And Full Verification

Files:
- Modify docs/architecture.md
- Modify docs/cli.md
- Modify docs/decision-support-design.md
- Modify docs/design-review.md
- Modify README.md
- Create tests/test_macro_repository.py only if a documented contract lacks coverage

- [ ] Step 1: Update documentation

Document the macro commands, point-in-time semantics, first-stage indicator scope, U.S. Treasury interpretation, A-share/U.S. market split, failure states, no-auto-trading boundary, and replay limitations. Reconcile the old design-review P0/P1 table with the actually implemented base capabilities, marking remaining unimplemented items explicitly rather than leaving the old baseline as if it were current.

- [ ] Step 2: Run repository and contract checks

~~~bash
.venv/bin/python -m unittest discover -s tests -q
.venv/bin/python scripts/check_repository.py
git diff --check
git status --short --branch
~~~

Expected: all tests pass, privacy guard passes, and pre-existing unrelated working-tree changes remain untouched.

- [ ] Step 3: Run a clean synthetic end-to-end macro scenario

Import synthetic CPI/PPI, credit, U.S. Treasury, DXY, oil, and copper observations; calculate transforms; evaluate China/global states; run one conditional transmission; build one scenario; render the JSON read model; replay it at an earlier as_of. Assert the earlier replay cannot see later data.

- [ ] Step 4: Commit documentation and final verification

~~~bash
git add docs/architecture.md docs/cli.md docs/decision-support-design.md docs/design-review.md README.md
git commit -m "docs: document macro engine and replay boundaries"
~~~

## Final Review Requirements

Before calling the implementation complete:

1. Run the complete test suite and scripts/check_repository.py on the final tree.
2. Review the complete task range against the spec, especially point-in-time revision selection, U.S. Treasury decomposition, A-share/U.S. split, missing-data degradation, and risk isolation.
3. Run git diff --check and inspect staged file names for private data.
4. Record any deferred minor issues in the SDD ledger.
5. Do not push to GitHub unless the user separately requests publication.
