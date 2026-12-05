"""Use only temporary synthetic databases. Intercept the server before it listens."""
from contextlib import closing, redirect_stderr, redirect_stdout
from importlib.util import find_spec
from io import StringIO
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from investment_ledger.cli import main
from investment_ledger.db import SCHEMA_VERSION, connect, initialize
from tests.test_web import WEB_DEPS_AVAILABLE


@unittest.skipUnless(WEB_DEPS_AVAILABLE and find_spec("uvicorn"), "web extra not installed")
class WebStartupTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)

    def start(self, path, *flags):
        errors = StringIO()
        with patch("uvicorn.run") as listen, redirect_stdout(StringIO()), redirect_stderr(errors):
            code = main(["web", "--db", str(path), *flags])
        return code, errors.getvalue(), listen

    def test_read_only_wrong_path_never_creates_a_database_or_serves(self):
        for flags in (("--read-only",), ("--read-only", "--demo-db", "--rotate-token")):
            with self.subTest(flags=flags):
                path = self.root / ("new-" + str(len(flags))) / "missing.sqlite"
                code, errors, listen = self.start(path, *flags)
                self.assertFalse(path.exists(), "read-only startup created the missing database")
                self.assertFalse(path.parent.exists())
                self.assertEqual(1, code)
                self.assertIn("does not exist", errors)
                listen.assert_not_called()

    def test_read_only_rejects_empty_partial_damaged_and_legacy_databases_without_writes(self):
        for kind in ("empty", "partial", "damaged", "legacy"):
            with self.subTest(kind=kind):
                folder = self.root / kind
                folder.mkdir()
                path = folder / "ledger.sqlite"
                if kind == "legacy":
                    with closing(connect(path)) as conn:
                        initialize(conn)
                        with conn:
                            conn.execute("UPDATE schema_meta SET value='5' WHERE key='schema_version'")
                        conn.execute("PRAGMA journal_mode=DELETE")
                elif kind == "partial":
                    with closing(sqlite3.connect(path)) as conn:
                        conn.execute("CREATE TABLE fixture(value TEXT)")
                elif kind == "damaged":
                    path.write_bytes(b"damaged synthetic SQLite header")
                else:
                    path.touch()
                contents = path.read_bytes()
                code, errors, listen = self.start(path, "--read-only")
                self.assertEqual(1, code)
                self.assertTrue(errors)
                listen.assert_not_called()
                self.assertEqual(contents, path.read_bytes())
                self.assertEqual([path], list(folder.glob("*.sqlite")))
                self.assertFalse((folder / "backups").exists())
                self.assertFalse((folder / "web-token").exists())

    def test_read_only_valid_database_keeps_its_journal_mode_and_serves_exact_path(self):
        from fastapi.testclient import TestClient

        path = self.root / "synthetic #1?100%.sqlite"
        with closing(connect(path)) as conn:
            initialize(conn)
            conn.execute("PRAGMA journal_mode=DELETE")
        contents = path.read_bytes()
        code, errors, listen = self.start(path, "--read-only", "--demo-db")
        self.assertEqual(0, code, errors)
        listen.assert_called_once()
        with TestClient(listen.call_args.args[0], base_url="http://127.0.0.1:8787") as client:
            health = client.get("/healthz").json()
        self.assertTrue(health["db_ok"], health)
        self.assertTrue(health["read_only"], health)
        self.assertEqual(SCHEMA_VERSION, health["schema_version"])
        self.assertEqual(contents, path.read_bytes())
        path.rename(path.with_suffix(".offline"))
        with TestClient(listen.call_args.args[0], base_url="http://127.0.0.1:8787") as client:
            self.assertFalse(client.get("/healthz").json()["db_ok"])
        self.assertFalse(path.exists())

    def test_regular_writable_startup_initializes_new_database(self):
        path = self.root / "new" / "synthetic.sqlite"
        code, errors, listen = self.start(path)
        self.assertEqual(0, code, errors)
        listen.assert_called_once()
        with closing(sqlite3.connect(path)) as conn:
            version = conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
        self.assertEqual((SCHEMA_VERSION,), version)
