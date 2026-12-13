import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from investment_ledger import db


class Upgrade(TestCase):
    def legacy(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        path = Path(home.name) / "old.db"
        conn = db.connect(path)
        self.addCleanup(conn.close)
        with patch.object(db, "_migration_steps", return_value=db._migration_steps()[:4]):
            db.initialize(conn)
        self.assertEqual("6", db._schema_version(conn))
        return conn, path

    def test_empty_upgrade(self):
        c, p = self.legacy()
        db.initialize(c)
        self.assertEqual("8", db._schema_version(c))
        self.assertFalse(db.validate_schema(c))
        self.assertEqual(1, len(list(p.parent.glob("backups/pre-v7*sqlite3"))))

    def test_partial_cards_and_seal(self):
        c, p = self.legacy()
        c.executescript("""
        CREATE TABLE research_pool_versions(pool TEXT NOT NULL, version INTEGER NOT NULL,source TEXT NOT NULL,
             recorded_at TEXT NOT NULL, receipt TEXT NOT NULL, PRIMARY KEY(pool,version));
        CREATE TABLE research_pool_cards(pool TEXT NOT NULL, version INTEGER NOT NULL, exchange TEXT NOT NULL,
            code TEXT NOT NULL,name TEXT NOT NULL,"group" TEXT NOT NULL, stage TEXT NOT NULL,thesis TEXT,
            falsifier TEXT, PRIMARY KEY(pool,version,exchange,code),
            FOREIGN KEY(pool,version) REFERENCES research_pool_versions(pool,version));
        INSERT INTO research_pool_versions VALUES('one',1,'s','2024-01-01T00:00:00Z','legacy');
        INSERT INTO research_pool_versions VALUES('two',1,'s','2024-01-01T00:00:00Z','other');
        INSERT INTO research_pool_cards VALUES('one',1,'HKEX','00001','A','core','draft','up','down');
        INSERT INTO research_pool_cards VALUES('two',1,'HKEX','00001','A','reserve','review','down','up');
        """)
        db.initialize(c)
        db.initialize(c)
        self.assertEqual(
            1, c.execute("select count(distinct security_id) from research_members").fetchone()[0]
        )
        self.assertEqual(
            2, c.execute("select count(*) from research_versions where kind='thesis'").fetchone()[0]
        )
        with self.assertRaises(sqlite3.IntegrityError):
            c.execute(
                "insert into research_pool_cards(pool,version,exchange,code,name,\"group\",stage) values('one',1,'SSE','600000','B','watch','draft')"
            )
        with closing(sqlite3.connect(next(p.parent.glob("backups/pre-v7*sqlite3")))) as old:
            self.assertEqual(
                "legacy",
                old.execute("select receipt from research_pool_versions where pool='one'").fetchone()[0],
            )

    def test_unknown_variant_rolls_back(self):
        c, p = self.legacy()
        c.execute("create table research_inbox(unexpected text)")
        c.commit()
        with self.assertRaises(ValueError):
            db.initialize(c)
        self.assertEqual("6", db._schema_version(c))
        self.assertIsNone(
            c.execute("select name from sqlite_master where name='research_versions'").fetchone()
        )

    def test_full_legacy_and_restore_reupgrade(self):
        import json

        from investment_ledger import research_schema as v7
        from investment_ledger.research_recovery import restore, validate
        from investment_ledger.research_store import digest
        from scripts.backup_db import backup

        c, p = self.legacy()
        with c:
            for ddl in v7.LEGACY:
                c.execute(ddl)
            c.execute(
                "INSERT INTO research_inbox VALUES('s','evt',?,'{}','2025-01-01','2025-01-01')",
                (digest(b"{}"),),
            )
            c.execute(
                "INSERT INTO research_review_items VALUES('i','s','evt','{}',?,'2025-01-01')",
                (json.dumps(dict(original_sha256=digest(b"{}"))),),
            )
            c.execute(
                "INSERT INTO research_review_decisions VALUES('i','acknowledged','fixture','2025-01-02','tester')"
            )
        db.initialize(c)
        previous = next(p.parent.glob("backups/pre-v7-*.bundle"))
        target = p.parent / "retry.db"
        restore(previous, target, backup)
        with closing(db.connect(target)) as again:
            self.assertEqual("6", db._schema_version(again))
            db.initialize(again)
            db.initialize(again)
            self.assertEqual(
                "acknowledged", again.execute("SELECT outcome FROM research_review_decisions").fetchone()[0]
            )
            self.assertEqual("ok", validate(again)["status"])
            self.assertEqual(
                0,
                again.execute("SELECT count(*) FROM research_versions WHERE kind='feedback'").fetchone()[0],
            )
            self.assertEqual(
                [tuple(x) for x in c.execute("select name from sqlite_master order by name")],
                [tuple(x) for x in again.execute("select name from sqlite_master order by name")],
            )

    def test_failure_during_migration_is_atomic(self):
        c, p = self.legacy()
        with patch("investment_ledger.research_schema.migrate", side_effect=ValueError("interrupted")):
            with self.assertRaisesRegex(ValueError, "interrupted"):
                db.initialize(c)
        self.assertFalse(c.in_transaction)
        self.assertEqual("6", db._schema_version(c))
        self.assertIsNone(
            c.execute("SELECT name FROM sqlite_master WHERE name='research_versions'").fetchone()
        )
        db.initialize(c)
        self.assertFalse(db.validate_schema(c))

    def test_external_legacy_attachments_required_and_adopted(self):
        import json

        from investment_ledger.research_recovery import validate
        from investment_ledger.research_store import digest, original

        c, path = self.legacy()
        data = b"synthetic filing"
        body = json.dumps(dict(raw_sha256=digest(data)))
        with c:
            c.execute(
                """INSERT INTO documents(document_id,kind,document_key,version,content_markdown,content_sha256,created_at,created_by)
                   VALUES('x','issuer_baseline','synthetic',1,?,?,'2024-01-01T00:00:00Z','test')""",
                (body, digest(body.encode())),
            )
        with self.assertRaisesRegex(ValueError, "missing_or_corrupt_original"):
            db.initialize(c)
        self.assertEqual("6", db._schema_version(c))
        external = path.parent / "archive"
        external.mkdir()
        source = external / "source.pdf"
        source.write_bytes(data)
        db.initialize(c, originals=external)
        source.unlink()
        self.assertEqual(data, original(c, digest(data)).read_bytes())
        self.assertEqual("ok", validate(c)["status"])

    def test_preflight_distinguishes_audit_not_yet_introduced_from_missing(self):
        from investment_ledger.app.uow import connect_readonly
        from investment_ledger.research_recovery import inspect_store
        from tests.test_db_v3 import _create_v2_database

        with TemporaryDirectory() as directory:
            path = Path(directory) / "old-v2.db"
            _create_v2_database(path)
            with closing(connect_readonly(path)) as old:
                before = inspect_store(old)
                self.assertEqual("2", before["schema"])
                self.assertIsNone(before["audit"])
                self.assertEqual("not_introduced", before["audit_status"])
                self.assertEqual(0, old.total_changes)
            with closing(db.connect(path)) as current:
                db.initialize(current)
                after = inspect_store(current)
                self.assertIs(after["audit"], True)
                self.assertEqual("verified", after["audit_status"])
                current.execute("DROP TABLE audit_log")
                damaged = inspect_store(current)
                self.assertIs(damaged["audit"], False)
                self.assertEqual("missing", damaged["audit_status"])
