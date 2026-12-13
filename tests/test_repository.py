import json
import os
from contextlib import closing
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import unquote


ROOT = Path(__file__).resolve().parents[1]


class RepositoryTests(unittest.TestCase):
    def test_installed_default_registries_load_outside_checkout(self):
        with tempfile.TemporaryDirectory() as cwd:
            result = subprocess.run(
                [sys.executable, '-c',
                 'from investment_ledger.industry_profiles import load_industry_profiles\n'
                 'from investment_ledger.macro_models import load_indicator_registry\n'
                 'load_industry_profiles()\nload_indicator_registry()'],
                cwd=cwd, capture_output=True, text=True,
            )
            self.assertEqual(0, result.returncode, result.stderr)

    def run_script(self, name, *args, cwd=None):
        script = ROOT / 'scripts' / name
        self.assertTrue(script.is_file(), f'missing repository tool: {name}')
        env = dict(os.environ, PYTHONPATH=str(ROOT / 'src'))
        return subprocess.run(
            [sys.executable, str(script), *map(str, args)],
            cwd=cwd, env=env, text=True, capture_output=True,
        )

    def test_synthetic_demo_runs_outside_checkout_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / 'demo output'
            result = self.run_script('demo.py', '--out', output, cwd=temp)
            self.assertEqual(0, result.returncode, result.stderr)
            summary = json.loads((output / 'reports/run-summary.json').read_text())
            self.assertEqual('success', summary['status'])
            self.assertEqual(
                {'actual', 'no_leverage', 'red_gate', 'full_rules'},
                set(summary['scenarios']),
            )
            with closing(sqlite3.connect(output / 'ledger.sqlite3')) as conn:
                self.assertEqual(3, conn.execute('SELECT count(*) FROM trades').fetchone()[0])
                self.assertGreater(conn.execute(
                    "SELECT count(*) FROM replay_events WHERE scenario = 'no_leverage' "
                    "AND decision = 'blocked'"
                ).fetchone()[0], 0)
            self.assertIn('SYNTHETIC', (output / 'README.md').read_text())
            before = (output / 'reports/run-summary.json').read_bytes()
            again = self.run_script('demo.py', '--out', output, cwd=temp)
            self.assertNotEqual(0, again.returncode)
            self.assertEqual(before, (output / 'reports/run-summary.json').read_bytes())

    def test_backup_captures_wal_and_refuses_existing_destination(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'live database.sqlite3'
            target = Path(temp) / 'backup.sqlite3'
            with closing(sqlite3.connect(source)) as conn:
                conn.execute('PRAGMA journal_mode=WAL')
                conn.execute('CREATE TABLE evidence(value TEXT)')
                conn.execute("INSERT INTO evidence VALUES('synthetic')")
                conn.commit()
                result = self.run_script('backup_db.py', source, target)
                self.assertEqual(0, result.returncode, result.stderr)
                with closing(sqlite3.connect(target)) as backup:
                    self.assertEqual('synthetic', backup.execute('SELECT value FROM evidence').fetchone()[0])
                self.assertEqual(0o600, target.stat().st_mode & 0o777)
                before = target.read_bytes()
                again = self.run_script('backup_db.py', source, target)
                self.assertNotEqual(0, again.returncode)
                self.assertEqual(before, target.read_bytes())

    def test_backup_missing_source_does_not_create_source_or_destination(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'missing.sqlite3'
            target = Path(temp) / 'target.sqlite3'
            result = self.run_script('backup_db.py', source, target)
            self.assertNotEqual(0, result.returncode)
            self.assertFalse(source.exists())
            self.assertFalse(target.exists())

    def test_mobile_export_cannot_be_staged_as_a_normal_json_file(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            (root / 'renamed.json').write_text(
                '{"schemaVersion":1,"accountRef":"acc_00000000","positions":[],'
                '"includesBalances":false,"ledgerCutoff":"synthetic"}'
            )
            (root / 'fixture.mobile.json').write_text('{}')
            (root / 'renamed-finance.json').write_text('{"contract":"personal-finance.mobile.v1","net":123}')
            (root / 'renamed-ledger.json').write_text('{"contract":"wealthos.ledger.v1"}')
            (root / 'signed.json').write_text('{"payload":"synthetic","signature":"synthetic"}')
            (root / 'valuation.json').write_text('{"contract":"wealthos.investment.v2"}')
            sample = root / 'ios/Cockpit/Resources/Sample.json'
            sample.parent.mkdir(parents=True)
            sample.write_bytes((root / 'renamed.json').read_bytes())
            subprocess.run(['git', '-C', temp, 'add', '.'], check=True)
            blocked = self.run_script('check_repository.py', '--root', root)
            self.assertNotEqual(0, blocked.returncode)
            self.assertIn('renamed.json', blocked.stdout)
            self.assertIn('fixture.mobile.json', blocked.stdout)
            self.assertIn('renamed-finance.json', blocked.stdout)
            self.assertIn('renamed-ledger.json', blocked.stdout)
            self.assertIn('Sample.json', blocked.stdout)
            self.assertIn('signed.json', blocked.stdout)
            self.assertIn('valuation.json', blocked.stdout)

    def test_publication_guard_reads_index_not_working_copy(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            note = root / 'README.md'
            note.write_text('/' + 'Users/example/private.csv\n')
            subprocess.run(['git', '-C', temp, 'add', 'README.md'], check=True)
            note.write_text('Safe working copy does not replace staged content.\n')
            result = self.run_script('check_repository.py', '--root', root)
            self.assertNotEqual(0, result.returncode)
            self.assertIn('machine-local path', result.stdout)
            subprocess.run(['git', '-C', temp, 'add', 'README.md'], check=True)
            safe = self.run_script('check_repository.py', '--root', root)
            self.assertEqual(0, safe.returncode, safe.stdout + safe.stderr)
            private = root / 'data/private/notes.md'
            private.parent.mkdir(parents=True)
            private.write_text('SYNTHETIC PRIVATE DATA\n')
            subprocess.run(['git', '-C', temp, 'add', '.'], check=True)
            blocked = self.run_script('check_repository.py', '--root', root)
            self.assertNotEqual(0, blocked.returncode)
            self.assertIn('private/generated path', blocked.stdout)

    def test_ignore_rules_protect_private_data_but_allow_examples(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            rules = ROOT / '.gitignore'
            self.assertTrue(rules.is_file())
            (root / '.gitignore').write_bytes(rules.read_bytes())
            subprocess.run(['git', 'init', '-q', temp], check=True)
            for path in ('data/private/report.md', 'data/demo/result.json', '.env',
                         'accidental.sqlite3-wal', 'credit-holdings.csv',
                         'private/notes.md', 'reports/weekly.md'):
                with self.subTest(path=path):
                    checked = subprocess.run(['git', '-C', temp, 'check-ignore', '-q', path])
                    self.assertEqual(0, checked.returncode)
            checked = subprocess.run(['git', '-C', temp, 'check-ignore', '-q', 'examples/synthetic/trades.csv'])
            self.assertEqual(1, checked.returncode)

    def test_framework_links_stay_inside_repository_and_resolve(self):
        files = [ROOT / 'README.md', *ROOT.glob('docs/**/*.md'),
                 *ROOT.glob('framework/**/*.md'), *ROOT.glob('templates/**/*.md')]
        for path in files:
            self.assertTrue(path.is_file(), str(path))
            text = path.read_text(encoding='utf-8')
            self.assertNotIn('[[', text, str(path))
            for target in re.findall(r'\]\(([^)]+)\)', text):
                if '://' in target or target.startswith(('#', 'mailto:')):
                    continue
                local = unquote(target.split('#', 1)[0].strip('<>'))
                resolved = (path.parent / local).resolve()
                with self.subTest(path=path.relative_to(ROOT), target=target):
                    self.assertTrue(resolved.is_relative_to(ROOT))
                    self.assertTrue(resolved.exists())


if __name__ == '__main__':
    unittest.main()
