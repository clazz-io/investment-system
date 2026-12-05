# Household wealth snapshot export

Install the optional dependency with `python -m pip install -e '.[wealth]'`. The `ledger export-wealth` command reads an existing database through the query-only connection. It exports one alias, the opaque source account reference, valuation time, source availability time and account-level amounts. The household application verifies the Ed25519 signature and pins the public key and source account together. The file is private financial information.

For a new verified holdings import, include `currency` and `valuation_at` in the ordinary summary file. Use an explicit offset and the date printed on the underlying valuation. The importer records the two supplied values in the same transaction as the source batch. Historical snapshots without evidence of currency or valuation time produce an unavailable result. Rebuilding an isolated investment database from the original source documents is an option for historical verification.

```sh
ledger export-wealth --db "$INV_DB" --account "$INV_ACCOUNT" --alias securities \
  --as-of "$VALUATION_DAY" --revision 1 --signing-key "$SIGNING_KEY" --out "$NEW_FILE"
```

Set the environment variables to local paths and a date. The destination must be new and its parent must be a private directory outside Git. Protect the signing key with owner-only permissions. See the financial application's trial runbook for initial key generation, pairing, restore testing and reconciliation.

The v1 envelope contains `contract`, `origin_ref`, `valuation_at`, `snapshot` and `signature`. Sign the UTF-8 JSON object of the first four fields with sorted keys, non-ASCII characters unescaped and compact separators. The signature is base64 text. Amounts are integer minor units. Same-day CNY valuation, successful holdings batch, verified positions, exact market-value and net-asset checks and a plausible timestamp are required for complete components. A failed check yields a reason code and null amounts. A request for a later date retains the missing/stale status until a matching valuation exists. A revision identifies immutable content for one account and date.

The sum of all explicitly disclosed position-level financing balances is a lower bound for the account debt. A summary below that bound is unavailable even when its cash and net value balance algebraically. A missing or invalid source time cannot certify a balance. An unavailable observation without a reliable source time uses its export time; use the saved envelope for retries and a new revision for a new observation.
