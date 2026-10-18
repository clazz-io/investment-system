# Portable Repository Migration

Scope: consolidate the reusable framework and existing Python ledger; preserve
original sources, trading rules, immutable evidence and private data boundaries.
Do not add order execution, data scraping or a UI during packaging.

1. Copy only source, tests, versioned configs, framework documents and templates.
2. Separate personal account examples and archives from publishable documents.
3. Replace machine paths and vault-only links with repository-relative references.
4. Add synthetic end-to-end demo, SQLite backup and Git-index privacy guard.
5. Run full tests from a fresh virtualenv and an isolated packaged checkout.
6. Initialize a local `main` repository; inspect staged files. No remote push.

Acceptance: source checkout is self-contained; fixture demo works without real
data; backup preserves committed WAL; ignored data stays out of the Git index;
internal document links resolve; existing tests retain their behavioral coverage.

Python/macOS verification is local. Other configured CI environments are only
verified when CI executes. Native Windows remains unsupported; use WSL2.
