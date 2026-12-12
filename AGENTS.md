# Repository Guidance

- Keep the project self-contained. Do not read a sibling vault or a developer's
  home directory as an implicit runtime dependency.
- Preserve the ledger's accounting, immutable evidence and missing-data semantics.
  This repo does not place broker orders or claim validated strategy returns.
- Runtime code is in `src/investment_ledger`; docs are in `framework` and `docs`.
  `config` contains versioned machine rules; richer framework text is not proof
  that the corresponding rule is implemented in code.
- Use Python 3.11-3.13 on macOS/Linux or WSL2. Install with `python -m pip install -e .`.
- Run `python -m unittest discover -s tests -v` and `python scripts/demo.py`.
- Never commit `data/private`, real broker CSVs, SQLite databases, account
  screenshots, filled templates, personal reports, secrets or absolute home paths.
- Use synthetic fixtures only. Run `python scripts/check_repository.py` after
  staging and review the staged diff before any commit or publication.
- Use `scripts/backup_db.py` for SQLite snapshots, not a copy of a live DB file.
- Do not push, upload data, create a remote or change repository visibility
  unless the user explicitly asks for that operation.
- For cockpit changes, follow `docs/architecture-charter.md` and the release
  contracts in `docs/core-loop-development-design.md`. Record design conflicts
  in `docs/architecture.md` before changing accounting, risk or replay semantics.
