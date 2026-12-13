"""Check Git index contents for common private-data publication mistakes.

This is a guardrail, not a substitute for reviewing every staged diff.
"""

import argparse
import hashlib
from pathlib import Path, PurePosixPath
import re
import subprocess


PRIVATE_ROOTS = {'data', 'private', 'reports', 'backups', '.venv', '.obsidian', '.superpowers'}
# Only the reviewed synthetic fixtures may use the mobile snapshot formats.
JOURNEY_SHA256 = '69ad0ded84796725ad68bc45d4dad3e295a0ef5d44cb1ad365e8004f36695a4c'
LEDGER_SHA256 = '30c5081f7a5d3e7a21c8e2e50a2d2afdb88ed2ae38deeaa49588f962ca34ecae'
SAMPLE_SHA256 = '3116385165f9036f64e61f77a3bc715504bd166845eb5de38bdad00b32cd5f4e'
FINANCE_SHA256 = '65116cf65054656e7398df0f7d50a91c182fa8ea6a9ff145002e507b55d43a9a'
SECRET_PATTERNS = (
    re.compile(r'(?:ghp_|github_pat_|sk-)[A-Za-z0-9_\-]{20,}'),
    re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----'),
)
LOCAL_PATH = re.compile(r'/(?:Users|home)/[A-Za-z0-9_.-]+/')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    root = args.root.resolve()

    def git(*command):
        return subprocess.check_output(['git', '-C', str(root), *command])

    entries = git('ls-files', '--stage', '-z').split(b'\0')
    issues = []
    count = 0
    for entry in entries:
        if not entry:
            continue
        metadata, raw_path = entry.split(b'\t', 1)
        mode, object_id, stage = metadata.decode('ascii').split()
        name = raw_path.decode('utf-8')
        path = PurePosixPath(name)
        count += 1
        if stage != '0' or mode != '100644' and mode != '100755':
            issues.append((name, 'unmerged entry, symlink or submodule needs manual review'))
            continue
        private = path.parts[0] in PRIVATE_ROOTS and name != 'data/README.md'
        private |= '.env' == path.name or path.name.startswith('.env.') and path.name != '.env.example'
        private |= bool(re.search(r'\.(?:sqlite\w*|db)(?:-[\w]+)?$', path.name))
        private |= path.name.lower().endswith('.mobile.json')
        private |= path.suffix.lower() in {'.xlsx', '.xls', '.zip', '.gz', '.tar'}
        private |= path.suffix.lower() == '.csv' and path.parts[:2] != ('examples', 'synthetic')
        private |= any(label in name for label in ('广发', '易淘金'))
        if private:
            issues.append((name, 'private/generated path is in the Git index'))
            continue
        content = git('cat-file', 'blob', object_id).decode('utf-8', errors='replace')
        if content.lstrip().startswith('{') and all(f'"{key}"' in content for key in (
            'schemaVersion', 'accountRef', 'includesBalances', 'positions', 'ledgerCutoff'
        )):
            if (name != 'ios/Cockpit/Resources/Sample.json'
                    or hashlib.sha256(content.encode()).hexdigest() != SAMPLE_SHA256):
                issues.append((name, 'private mobile snapshot in staged content'))
        if content.lstrip().startswith('{') and 'personal-finance.mobile.' in content:
            if (name != 'ios/Cockpit/Resources/June.json'
                    or hashlib.sha256(content.encode()).hexdigest() != FINANCE_SHA256):
                issues.append((name, 'private household summary in staged content'))
        journey = (name == 'ios/Cockpit/Resources/Journey.json'
                   and hashlib.sha256(content.encode()).hexdigest() == JOURNEY_SHA256)
        if not journey and content.lstrip().startswith('{') and 'wealthos.ledger.' in content:
            if (name != 'ios/Cockpit/Resources/Ledger.json'
                    or hashlib.sha256(content.encode()).hexdigest() != LEDGER_SHA256):
                issues.append((name, 'private WealthOS ledger in staged content'))
        if not journey and content.lstrip().startswith('{') and (
            'wealthos.investment.v2' in content or 'wealthos.wealth.v1' in content or
            ('"payload"' in content and '"signature"' in content)
        ):
            issues.append((name, 'broker or consolidated snapshot in staged content'))
        if LOCAL_PATH.search(content):
            issues.append((name, 'machine-local path is in staged content'))
        if any(pattern.search(content) for pattern in SECRET_PATTERNS):
            issues.append((name, 'possible credential is in staged content'))
    if not count:
        print('No indexed files: stage the intended source files first.')
        return 1
    for name, reason in issues:
        print(f'BLOCKED: {name}: {reason}')
    if issues:
        return 1
    print(f'Checked {count} indexed files; no configured privacy patterns found.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
