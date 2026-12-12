# Migration Verification

## 2026-12-12 · R0 / R1

本轮基线、任务判定、回归记录与未验收项见 [投资驾驶舱实施记录](research-verification.md#r0r1-交付矩阵)。按 [双库演练](cli.md#r1-本机演练) 和 [恢复步骤](local-data.md#v7-完整恢复演练) 复现。下方为早期迁移记录，不代表 v7 的测试结果。

## Earlier migration

Verified locally on 2026-10-18, macOS:

- Python 3.13: clean virtualenv, editable install, all 269 tests passed.
- Python 3.12: all 269 tests passed.
- Exported only Git-index files to an unrelated temporary directory; installed a
  non-editable wheel in another fresh virtualenv. All 269 tests passed without
  `PYTHONPATH`, and the synthetic demo ran from outside the checkout.
- Demo imported three invented trades, prices and classifications, rebuilt the
  synthetic account, checked risk, produced four-scenario reports and validated
  the database. This is a software check, not an investment-performance claim.
- Original ledger `src/investment_ledger` and versioned `config` contents were
  unchanged by migration. One old documentation test was repointed inside the
  standalone repo, and six repository regression tests were added.
- SQLite backup integrity/schema validation passed; per-table row counts matched
  the source snapshot. Private rows and reports are not included in this document.
- Framework/template YAML headers parsed successfully; local Markdown links
  resolved inside the repository.
- The staged-file privacy guard passed. Under `data/`, only `README.md` was
  indexed; private files and demo outputs were ignored.

Not verified here: Linux/WSL2 execution and Python 3.11. CI is configured for
macOS/Linux on Python 3.11, 3.12 and 3.13 but has not run on GitHub yet.
Native Windows Python is unsupported. At the initial migration checkpoint, no
remote repository had been created or pushed. Subsequent publication and CI
results can be checked in the GitHub repository and its Actions history.
An independent reviewer could not complete because its execution quota was
unavailable. The scripts received a local read-through; this is not an
independent-review approval.

Reproduce software checks from the repository root:

```bash
python -m unittest discover -s tests -q
python scripts/demo.py
python scripts/check_repository.py
```

Source and rule changes after this snapshot require fresh verification. The
privacy scanner only recognizes configured patterns; human review is required.
