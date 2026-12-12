"""Create a consistent SQLite backup without overwriting an existing file."""

import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--bundle", action="store_true")
    mode.add_argument("--restore", action="store_true")
    parser.add_argument("--originals", type=Path)
    args = parser.parse_args()
    source = args.source.expanduser().resolve()
    target = args.destination.expanduser().absolute()
    if args.bundle or args.restore:
        from investment_ledger.research_recovery import bundle, restore

        if args.bundle:
            bundle(source, target, backup, args.originals)
        else:
            restore(source, target, backup)
        return 0
    backup(source, target)
    return 0


def backup(source, target):
    if not source.is_file():
        raise ValueError("source database does not exist")
    if source == target.resolve() or target.exists() or target.is_symlink():
        raise ValueError("destination already exists or is the source; refusing to overwrite")
    target.parent.mkdir(parents=True, exist_ok=True)
    owned = False
    try:
        descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        owned = True
        os.close(descriptor)
        with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as src:
            with closing(sqlite3.connect(target)) as dst:
                src.backup(dst)
                if dst.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                    raise ValueError('backup failed SQLite integrity check')
                dst.execute('PRAGMA journal_mode=DELETE')
        with target.open('rb') as handle:
            os.fsync(handle.fileno())
    except Exception:
        if owned:
            target.unlink(missing_ok=True)
        raise
    print(f'Backup created: {target}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
