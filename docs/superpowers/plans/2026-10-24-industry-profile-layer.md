# Industry Profile Layer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a versioned industry-profile registry that tells the investment system which industry evidence and valuation candidates apply, while never turning industry outlook into an automatic valuation or trading permission.

**Architecture:** Keep the profile catalog in `config/industry-profiles-v1.json` and implement a pure, dependency-free registry in `src/investment_ledger/industry_profiles.py`. The registry resolves an industry alias plus the existing `stock_type` vocabulary, flattens required evidence, and evaluates only evidence presence/status/freshness. Add a database-free read-only CLI command that exposes the contract; do not modify schema, risk limits, broker imports, or sector-state calculations in this phase.

**Tech Stack:** Python 3.11-3.13, standard library only for runtime, JSON configuration, `unittest`, existing `argparse` CLI.

**Spec:** `docs/superpowers/specs/2026-10-24-industry-profile-design.md`

## Global Constraints

- Industry templates are evidence contracts, not stock recommendations, price targets, automatic valuation, or position permissions.
- Use the existing classification values: `value`, `stable_growth`, `growth`, `cycle`, `theme`, `turnaround`.
- Unknown industries and incompatible stock types must not silently fall back to the nearest profile.
- Missing or stale required evidence must remain `unverified` or `blocked`; defaults must never be presented as verified facts.
- Do not add runtime dependencies, real market-data calls, database tables, broker integrations, or automatic PE/PB/PEG calculations.
- Do not modify unrelated uncommitted files. Stage only files belonging to the current task before each commit.
- Preserve existing risk limits and sector-state permissions; the new module may only add evidence requirements or block a downstream conclusion.

## Review Focus

- Alias normalization must not map an unknown or ambiguous industry to a profile; test unknown and duplicate aliases in Task 1.
- A valid industry with an incompatible `stock_type` must not receive valuation candidates; test the incompatible resolution in Task 1.
- Evidence with a valid status but an expired `as_of` date must not be treated as verified; test stale evidence in Task 1.
- CLI failure output must remain machine-readable with a nonzero exit code and no database access; test unknown and list/query behavior in Task 2.
- The registry must work from a cloned checkout without relying on a developer home directory or private account data; test explicit/default config paths and repository publication checks in Task 3.

### Task 1: Versioned Registry And Evidence Evaluator

**Files:**
- Create: `config/industry-profiles-v1.json`
- Create: `src/investment_ledger/industry_profiles.py`
- Create: `tests/test_industry_profiles.py`

**Interfaces:**
- Consumes: the existing stock classification strings and the approved profile schema in the spec.
- Produces: `load_industry_profiles(path: Path | None = None) -> IndustryProfileRegistry`, `resolve_industry_profile(registry: IndustryProfileRegistry, industry: str, stock_type: str | None) -> ProfileResolution`, `required_industry_evidence(resolution: ProfileResolution) -> dict[str, object]`, and `evaluate_evidence_status(resolution: ProfileResolution, supplied: Mapping[str, Mapping[str, object]], as_of: str | None = None) -> EvidenceStatus`.

- [ ] **Step 1: Write the failing registry and status tests**

  Add `unittest` coverage for:

  ```python
  registry = load_industry_profiles(PROFILE_PATH)
  self.assertEqual(6, len(registry.profiles))
  self.assertEqual("technology_growth", registry.resolve("AI").profile_id)
  self.assertEqual("cyclical_resources", registry.resolve("煤炭").profile_id)
  self.assertEqual("unknown_industry", resolve_industry_profile(registry, "未知行业", "growth").status)
  self.assertEqual("incompatible_stock_type", resolve_industry_profile(registry, "银行", "growth").status)
  ```

  Also specify the exact evidence contract used by the fixtures: every profile has `outlook.drivers`, `outlook.leading_indicators`, `outlook.cycle_required`, `outlook.competition_checks`, `company_evidence` groups, `risk_checks`, `freshness_days`, and `degradation`; a supplied item is `{"status": "verified", "as_of": "YYYY-MM-DD"}`.

- [ ] **Step 2: Run the focused tests and verify the expected failure**

  Run:

  ```bash
  .venv/bin/python -m unittest tests.test_industry_profiles -v
  ```

  Expected: collection fails because `config/industry-profiles-v1.json` and `investment_ledger.industry_profiles` do not exist yet. Do not add compatibility shims before the failure is observed.

- [ ] **Step 3: Add the six profile definitions**

  Create `config/industry-profiles-v1.json` with `schema_version: "1"` and six unique profiles:

  - `technology_growth`: aliases `AI`, `半导体`, `通信`, `机器人`, `智能驾驶`; stock types `growth`, `theme`; valuation candidates `technology_growth`, `theme`; requires value-chain dependency evidence.
  - `cyclical_resources`: aliases `煤炭`, `有色`, `油气`, `化工`, `航运`; stock type `cycle`; valuation candidate `cyclical`; requires cycle state and normalized earnings evidence.
  - `power_equipment`: aliases `电网设备`, `变压器`, `储能`, `自动化`; stock types `stable_growth`, `growth`, `cycle`; valuation candidates `stable_growth`, `technology_growth`, `cyclical`; requires orders, receivables/cash collection, capex and grid-investment-cycle evidence.
  - `pharma_healthcare`: aliases `创新药`, `医疗器械`, `CXO`, `医疗服务`; stock types `stable_growth`, `growth`, `turnaround`; valuation candidates `stable_growth`, `technology_growth`, `turnaround`; requires R&D stage, commercialization, cash runway and regulatory evidence.
  - `consumer_stable`: aliases `食品饮料`, `白酒`, `家电`, `零售`, `消费服务`; stock types `value`, `stable_growth`; valuation candidates `value_dividend`, `stable_growth`; requires demand, pricing, channel inventory and brand/channel evidence.
  - `bank_financial`: aliases `银行`, `保险`, `券商`, `金融`; stock types `value`; valuation candidates `bank_financial`, `value_dividend`; requires PB-ROE, NIM, asset quality, provision coverage, capital and dividend evidence.

  Each profile must include explicit freshness days and degradation behavior: stale or missing valuation prerequisites produce `block_valuation`, while missing risk checks produce `block_trade`.

- [ ] **Step 4: Implement the pure registry and status evaluator**

  Implement frozen dataclasses or equivalent immutable value objects with JSON-safe `to_dict()` methods. Normalize lookup strings with `strip().casefold()`, preserve the original display name, and reject duplicate profile IDs or aliases during load. Compute a deterministic SHA-256 hash from canonical JSON.

  Required behavior:

  ```python
  resolution = resolve_industry_profile(registry, "AI", "growth")
  # resolution.status == "resolved"
  # resolution.valuation_candidates == ("technology_growth", "theme")

  requirements = required_industry_evidence(resolution)
  # contains industry_outlook, company_evidence, risk_checks,
  # freshness_days, valuation_candidates, template_version, template_sha256

  status = evaluate_evidence_status(
      resolution,
      {"outlook.demand": {"status": "verified", "as_of": "2026-10-20"}},
      as_of="2026-10-24",
  )
  # status.status is "unverified" or "blocked" until all required checks pass
  ```

  `evaluate_evidence_status` must validate ISO dates, classify supplied records as missing/unverified/stale/verified, and return reason codes plus the exact missing keys. It must not inspect numeric values or infer industry strength.

- [ ] **Step 5: Run the focused tests and verify they pass**

  Run:

  ```bash
  .venv/bin/python -m unittest tests.test_industry_profiles -v
  ```

  Expected: all registry, alias, schema, incompatibility, missing, stale and verified-status tests pass.

- [ ] **Step 6: Commit the task**

  ```bash
  git add config/industry-profiles-v1.json src/investment_ledger/industry_profiles.py tests/test_industry_profiles.py
  git commit -m "feat: add versioned industry profile registry"
  ```

### Task 2: Database-Free Industry Profile CLI

**Files:**
- Modify: `src/investment_ledger/cli.py` in `_parser`, `_execute`, and `main`-adjacent command handling
- Modify: `tests/test_cli.py` with isolated CLI tests

**Interfaces:**
- Consumes: `IndustryProfileRegistry`, `ProfileResolution`, `required_industry_evidence`, and the default/explicit config path from Task 1.
- Produces: `ledger industry-profile --list [--config PATH] [--json]` and `ledger industry-profile --industry INDUSTRY [--stock-type TYPE] [--config PATH] [--json]`.

- [ ] **Step 1: Write the failing CLI tests**

  Add tests that call the existing `main()` helper without initializing a database:

  ```python
  code, output, error = self.run_cli("industry-profile", "--industry", "AI", "--stock-type", "growth", "--json")
  self.assertEqual(0, code)
  payload = json.loads(output)
  self.assertEqual("resolved", payload["status"])
  self.assertEqual("technology_growth", payload["profile_id"])

  code, output, error = self.run_cli("industry-profile", "--industry", "未知行业", "--stock-type", "growth", "--json")
  self.assertNotEqual(0, code)
  self.assertEqual("unknown_industry", json.loads(output)["status"])
  ```

  Assert the actual contract: `output` parses as JSON, `error` contains the reason text, and the temporary directory has no SQLite file. Add list-mode assertions for six profiles and a non-JSON human-readable mode assertion.

- [ ] **Step 2: Run the focused CLI tests and verify they fail**

  Run:

  ```bash
  .venv/bin/python -m unittest tests.test_cli.CliTests.test_industry_profile_cli -v
  ```

  Expected: argument parsing fails because the `industry-profile` subcommand is not registered.

- [ ] **Step 3: Add the parser and dispatch path**

  Register a database-free parser before the database commands:

  ```python
  industry_profile = sub.add_parser("industry-profile")
  mode = industry_profile.add_mutually_exclusive_group(required=True)
  mode.add_argument("--list", action="store_true")
  mode.add_argument("--industry")
  industry_profile.add_argument("--stock-type", choices=("value", "stable_growth", "growth", "cycle", "theme", "turnaround"))
  industry_profile.add_argument("--config")
  industry_profile.add_argument("--json", action="store_true")
  ```

  Handle this command before `_open_initialized(args.db)` because it has no `--db`. The default config lookup must use the repository `config/` path when running from a checkout; an explicit `--config` must work from any current directory. For query mode, print a payload containing `status`, `reason_codes`, `profile_id` when resolved, `valuation_candidates`, `required_evidence`, `template_version`, and `template_sha256`. For unknown/incompatible status, print the JSON payload when `--json`, then raise a `ValueError` so `main()` returns 1 and writes an error to stderr. List mode returns all six profiles in stable `profile_id` order and exits 0.

- [ ] **Step 4: Run the focused CLI tests and verify they pass**

  Run:

  ```bash
  .venv/bin/python -m unittest tests.test_cli.CliTests.test_industry_profile_cli -v
  ```

  Expected: resolved query, unknown query, incompatible query, list mode, explicit config path and no-database-side-effect tests pass.

- [ ] **Step 5: Commit the task**

  ```bash
  git add src/investment_ledger/cli.py tests/test_cli.py
  git commit -m "feat: expose industry profiles through CLI"
  ```

### Task 3: Documentation, Repository Guard, And Full Verification

**Files:**
- Modify: `docs/cli.md` with the command contract and examples
- Modify: `docs/architecture.md` with the industry-profile layer and its boundary
- Modify: `framework/Investment-System/decision/valuation-models.md` with a link to the registry and the rule that profile candidates are not final models
- Modify: `README.md` only if the quickstart needs the new read-only command

**Interfaces:**
- Consumes: the CLI behavior and profile schema from Tasks 1-2.
- Produces: reproducible documentation, a tracked config file, and a verified full branch.

- [ ] **Step 1: Update the documentation**

  In `docs/cli.md`, document the two CLI forms, the JSON fields, the nonzero unknown/incompatible behavior, the database-free nature of the command, and the fact that a profile only describes evidence requirements. In `docs/architecture.md`, place the module between point-in-time classification and the decision/valuation layer. In `valuation-models.md`, link to the profile registry and state that profile candidates must be reconciled with the individual stock classification and real-time evidence.

- [ ] **Step 2: Run all verification checks**

  Run each command and read the complete result:

  ```bash
  .venv/bin/python -m unittest discover -s tests -q
  .venv/bin/python scripts/check_repository.py
  git diff --check HEAD~3..HEAD
  git status --short --branch
  ```

  Expected: the complete suite passes; the privacy guard passes; the diff has no newly introduced whitespace errors; and only the pre-existing unrelated working-tree modifications remain unstaged. Also run the CLI manually from the repository root:

  ```bash
  .venv/bin/python -m investment_ledger.cli industry-profile --list --json
  .venv/bin/python -m investment_ledger.cli industry-profile --industry AI --stock-type growth --json
  ```

- [ ] **Step 3: Commit the task**

  ```bash
  git add docs/cli.md docs/architecture.md framework/Investment-System/decision/valuation-models.md README.md
  git commit -m "docs: document industry profile workflow"
  ```

- [ ] **Step 4: Final review**

  Review the complete branch against the design spec, with special attention to unknown aliases, stale evidence, CLI database isolation, and unchanged risk limits. Record any deferred minor findings explicitly; do not push to GitHub unless the user separately requests publication.
