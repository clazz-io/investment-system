# Local Data Only

Only this README is tracked. Everything else under `data/` is ignored.

- `private/ledger.sqlite3`: current local account database, when supplied.
- `private/inputs/`: real inputs and account summaries.
- `private/reports/`: generated reports.
- `private/journal/`: personal notes and historical analysis.
- `private/backups/`: consistent SQLite snapshots, transferred securely.
- `demo/`: separate synthetic runs, never mixed with the private account.

Clone alone does not restore real data. Read [migration guidance](../docs/local-data.md).
