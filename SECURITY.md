# Data Safety

Do not report a problem by attaching a real account database, broker export,
credentials, raw log or screenshot. Reproduce with synthetic data first.

`.gitignore` prevents normal accidental additions but does not remove previously
tracked files, protect files uploaded in a browser or stop `git add -f`.
`scripts/check_repository.py` checks indexed files for common risks, not all
personal information. Review every staged diff before publishing.

If a credential was published, revoke it first. Removing a file in a later
commit does not remove Git history. If financial data was published, restrict
access and assess the disclosure before rewriting history; do not assume a
history rewrite removes existing clones.

See [private data policy](docs/local-data.md).
