"""Run the real CLI on synthetic inputs, never on the private account."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, help='New output directory; must not exist')
    args = parser.parse_args()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    output = (args.out or ROOT / 'data/demo' / f'{stamp}-{uuid4().hex[:8]}').resolve()
    if output.exists():
        parser.error('output directory already exists; refusing to overwrite')
    output.mkdir(parents=True, exist_ok=False)
    (output / 'README.md').write_text(
        '# SYNTHETIC DEMO ONLY\n\n'
        'Invented prices, trades and account. Not investment evidence or advice.\n',
        encoding='utf-8',
    )
    inputs = ROOT / 'examples/synthetic'
    db = str(output / 'ledger.sqlite3')
    rules = str(ROOT / 'config/rules-v1.json')
    opening = str(inputs / 'opening-state.json')
    commands = [
        ['init', '--db', db],
        ['import', '--db', db, '--account', 'synthetic-demo', '--broker', 'gf',
         '--file', str(inputs / 'trades.csv')],
        ['import-prices', '--db', db, '--file', str(inputs / 'prices.csv')],
        ['classify', '--db', db, '--file', str(inputs / 'classifications.csv')],
        ['rebuild', '--db', db, '--account', 'synthetic-demo', '--from', '2026-01-05',
         '--as-of', '2026-01-09', '--initial-state', opening,
         '--out', str(output / 'state.json')],
        ['risk-check', '--db', db, '--state', str(output / 'state.json'),
         '--as-of', '2026-01-09', '--rules', rules, '--out', str(output / 'risk.json')],
        ['replay', '--db', db, '--account', 'synthetic-demo', '--from', '2026-01-05',
         '--to', '2026-01-09', '--rules', rules, '--initial-state', opening,
         '--sample-label', 'in_sample', '--out', str(output / 'reports')],
        ['validate', '--db', db, '--json'],
    ]
    for command in commands:
        subprocess.run([sys.executable, '-m', 'investment_ledger', *command], check=True)
    summary = json.loads((output / 'reports/run-summary.json').read_text(encoding='utf-8'))
    if summary['status'] != 'success':
        raise RuntimeError('synthetic replay did not complete')
    print(f'SYNTHETIC demo complete: {output}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
