import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from investment_ledger.app.audit import verify
from investment_ledger.app.commands.research import import_release, VintageConflict
from investment_ledger.app.ports import Actor, FixedClock
from investment_ledger.app.queries.research import source_health
from investment_ledger.app.errors import AppError
from investment_ledger.db import connect, initialize
from investment_ledger.macro_data import ingest_releases
from investment_ledger.research_cli import ingest
from investment_ledger.cli import _parser
from investment_ledger.research_sources import parse_release

SID = "CN_NBS_AL_A00"
URL = "https://www.stats.gov.cn/sj/zxfb/202604/t20260401_123.html"


def sample(value="20000", unit="吨"):
    return (f'<meta name="PubDate" content="2026/04/04 09:30">'
            f'<meta name="ArticleTitle" content="2026年3月下旬流通领域重要生产资料市场价格变动情况">'
            f'<table><tr><td>产品名称</td><td>单位</td><td>本期价格（元）</td></tr>'
            f'<tr><td>铝锭（A00）</td><td>{unit}</td><td>{value}</td><td>0</td><td>0</td></tr></table>').encode()


class ResearchDataTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "research.db"
        self.conn = connect(self.db)
        self.addCleanup(self.conn.close)
        initialize(self.conn)
        self.clock = FixedClock(datetime(2026, 4, 5, tzinfo=timezone.utc))

    def load(self, **kwargs):
        return import_release(self.conn, self.clock, SID, URL, kwargs.pop("data", sample()), **kwargs)

    def test_receipt_revision_visibility(self):
        self.load(verified=True)
        self.assertEqual(0, self.load(verified=True)["inserted"])
        self.assertIsNone(source_health(self.conn, SID, "2026-04-04")["latest"])
        self.clock = FixedClock(datetime(2026, 4, 6, tzinfo=timezone.utc))
        self.load(data=sample("19000"), revision=1, verified=True)
        self.assertEqual("20000", source_health(self.conn, SID, "2026-04-05")["latest"]["value"])
        self.assertEqual("19000", source_health(self.conn, SID, "2026-04-06")["latest"]["value"])
        self.assertEqual("stale", source_health(self.conn, SID, "2026-05-01")["status"])
        self.assertTrue(verify(self.conn).ok)

    def test_dry_run_conflict_and_unreviewed(self):
        result = self.load(dry_run=True)
        self.assertEqual("unverified", result["verification_status"])
        self.assertEqual(0, self.conn.execute("SELECT count(*) FROM audit_log").fetchone()[0])
        self.load()
        with self.assertRaises(VintageConflict):
            self.load(data=sample("19999"))
        with self.assertRaisesRegex(ValueError, "expected next revision"):
            self.load(revision=4)
        self.assertEqual(1, self.conn.execute("SELECT count(*) FROM documents").fetchone()[0])

    def test_missing_unit_time_and_source(self):
        for data in (sample(unit="公斤"), sample(value=""), sample(value="NaN"),
                     sample().replace(b"2026/04/04", b"2027/04/04"),
                     sample().replace(b"09:30", b"09:30+05:00")):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.load(data=data)
        with self.assertRaises(ValueError):
            parse_release(SID, URL.replace("www.stats.gov.cn", "example.org"), sample())

    def test_network_error_is_audited_without_an_observation(self):
        args = _parser().parse_args(["research", "ingest", "--db", str(self.db), "--series", SID, "--url", URL])
        with patch("investment_ledger.research_cli.fetch", side_effect=TimeoutError("timeout")):
            with self.assertRaises(TimeoutError):
                ingest(self.conn, args, self.clock)
        health = source_health(self.conn, SID, "2026-04-05")
        self.assertEqual("failed", health["last_attempt"]["status"])
        self.assertIsNone(health["latest"])

    def test_release_id_collision_rolls_back_batch(self):
        release = dict(release_id="sample", period_end="2026-03-31", known_at="2026-04-05T00:00:00Z")
        ingest_releases(self.conn, self.clock, Actor(), SID, [release])
        with self.assertRaisesRegex(AppError, "immutable release conflict"):
            ingest_releases(self.conn, self.clock, Actor(), SID,
                            [dict(release, release_id="new"), dict(release, actual="2")])
        self.assertEqual(1, self.conn.execute("SELECT count(*) FROM analysis_releases").fetchone()[0])
