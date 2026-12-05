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
    return (
        f'<meta name="PubDate" content="2026/04/04 09:30">'
        f'<meta name="ArticleTitle" content="2026年3月下旬流通领域重要生产资料市场价格变动情况">'
        f"<table><tr><td>产品名称</td><td>单位</td><td>本期价格（元）</td></tr>"
        f"<tr><td>铝锭（A00）</td><td>{unit}</td><td>{value}</td><td>0</td><td>0</td></tr></table>"
    ).encode()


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

    def test_changed_page_wrapper_retains_canonical_receipt(self):
        self.load(verified=True)
        repeat = self.load(data=sample() + b"<!-- new rendering -->", verified=True)
        self.assertTrue(repeat["duplicate"])
        entries = [
            json.loads(r[0])
            for r in self.conn.execute(
                "SELECT detail_json FROM audit_log WHERE action='research.import' ORDER BY seq"
            )
        ]
        self.assertEqual(entries[0]["document_id"], entries[1]["document_id"])
        self.assertNotEqual(entries[0]["raw_sha256"], entries[1]["raw_sha256"])

    def test_missing_unit_time_and_source(self):
        for data in (
            sample(unit="公斤"),
            sample(value=""),
            sample(value="NaN"),
            sample().replace(b"2026/04/04", b"2027/04/04"),
            sample().replace(b"09:30", b"09:30+05:00"),
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.load(data=data)
        with self.assertRaises(ValueError):
            parse_release(SID, URL.replace("www.stats.gov.cn", "example.org"), sample())

    def test_network_error_is_audited_without_an_observation(self):
        args = _parser().parse_args(
            ["research", "ingest", "--db", str(self.db), "--series", SID, "--url", URL]
        )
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
            ingest_releases(
                self.conn,
                self.clock,
                Actor(),
                SID,
                [dict(release, release_id="new"), dict(release, actual="2")],
            )
        self.assertEqual(1, self.conn.execute("SELECT count(*) FROM analysis_releases").fetchone()[0])


class AluminumTests(unittest.TestCase):
    def scenario(self):
        path = Path(__file__).resolve().parents[1] / "examples/synthetic/aluminum-scenario.json"
        return json.loads(path.read_text())

    def test_cost_spread_sensitivity_and_missing(self):
        from decimal import Decimal
        from investment_ledger.aluminum import margin

        inputs = self.scenario()
        before = margin(inputs)
        self.assertEqual(Decimal(15168), Decimal(before["cost"]))
        self.assertEqual(Decimal(5832), Decimal(before["spread"]))
        inputs["inputs"]["aluminum"]["value"] = "20500"
        inputs["inputs"]["alumina"]["value"] = "1600"
        self.assertEqual(Decimal(1430), Decimal(margin(inputs)["spread"]) - Decimal(before["spread"]))
        del inputs["inputs"]["electricity"]
        self.assertIsNone(margin(inputs)["spread"])

    def test_reject_mixed_tax_period_and_units(self):
        from investment_ledger.aluminum import margin

        for field, value in (("tax_basis", "inclusive"), ("unit", "USD/t"), ("period_end", "2025-12-31")):
            data = self.scenario()
            data["inputs"]["alumina"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                margin(data)

    def test_price_alone_leaves_operations_unknown(self):
        from investment_ledger.app.queries.industries import aluminum_report

        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "synthetic.db")
            self.addCleanup(conn.close)
            initialize(conn)
            clock = FixedClock(datetime(2026, 4, 5, tzinfo=timezone.utc))
            import_release(conn, clock, SID, URL, sample(), verified=True)
            report = aluminum_report(conn, "2026-04-05")
            self.assertEqual(len(report["observations"]), 1)
            self.assertIsNone(report["observed_margin"]["spread"])
            self.assertTrue(all(v.startswith("unknown") for v in report["evidence"].values()))
            self.assertEqual([], report["company_disclosures"])
            self.assertEqual(report, aluminum_report(conn, "2026-04-05"))
            import_release(conn, clock, SID, URL, sample(), verified=True)
            repeated = aluminum_report(conn, "2026-04-05")
            self.assertEqual(report["evidence_card"], repeated["evidence_card"])
            from investment_ledger.app.commands.evidence import RecordEvidenceCommand, record_evidence

            later = FixedClock(datetime(2026, 4, 6, tzinfo=timezone.utc))
            cmd = RecordEvidenceCommand(actor=Actor("synthetic"), **report["evidence_card"])
            self.assertTrue(record_evidence(conn, later, cmd).created)
            self.assertFalse(record_evidence(conn, later, cmd).created)


class ResearchAdapterTests(unittest.TestCase):
    def test_offline_cli_archive_and_reports(self):
        from investment_ledger.research_cli import execute

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db = root / "facts.db"
            conn = connect(db)
            initialize(conn)
            conn.close()

            def run(*args):
                return execute(_parser().parse_args(["research", *map(str, args)]))

            self.assertTrue(any(s["series_id"] == SID for s in run("sources")))
            original = root / "sample.html"
            original.write_bytes(sample())
            archive = root / "originals"
            cmd = [
                "ingest",
                "--db",
                db,
                "--series",
                SID,
                "--file",
                original,
                "--url",
                URL,
                "--archive",
                archive,
                "--reviewed",
            ]
            self.assertEqual(0, run(*cmd, "--dry-run")["inserted"])
            self.assertFalse(archive.exists())
            with patch(
                "investment_ledger.research_cli.SystemClock",
                return_value=FixedClock(datetime(2026, 4, 5, tzinfo=timezone.utc)),
            ):
                self.assertEqual(1, run(*cmd)["inserted"])
                self.assertTrue(run(*cmd)["duplicate"])
            self.assertEqual(original.read_bytes(), next(archive.glob("*.html")).read_bytes())
            self.assertTrue(run("health", "--as-of", "2026-04-05", "--db", db))
            scenario = Path(__file__).resolve().parents[1] / "examples/synthetic/aluminum-scenario.json"
            text = run(
                "report",
                "aluminum",
                "--db",
                db,
                "--as-of",
                "2026-04-05",
                "--format",
                "markdown",
                "--scenario",
                scenario,
            )
            self.assertIn("5832", text)
            self.assertIn(URL, text)
            self.assertIn("缺基期", text)
            self.assertIn(
                "市场相对表现",
                run("report", "grid", "--db", db, "--as-of", "2026-04-05", "--format", "markdown"),
            )


class RegistryCompatibilityTests(unittest.TestCase):
    def test_research_only_macro_only_and_mixed_coverage(self):
        from investment_ledger.app.queries.validation import validation_result
        from investment_ledger.macro_data import ingest_observations
        from investment_ledger.macro_models import load_indicator_registry, load_research_registry

        macro = load_indicator_registry().definitions
        research = load_research_registry().definitions
        self.assertEqual(34, len(macro))
        self.assertTrue(set(macro).isdisjoint(research))
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "research.sqlite3")
            self.addCleanup(conn.close)
            initialize(conn)
            clock = FixedClock(datetime(2026, 4, 5, tzinfo=timezone.utc))
            import_release(conn, clock, SID, URL, sample(), verified=True)
            self.assertEqual("ok", validation_result(conn)["status"])
            row = dict(
                period_end="2026-03-31",
                published_at="2026-04-02T00:00:00Z",
                known_at="2026-04-03T00:00:00Z",
                value="1",
                source_record_id="synthetic",
            )
            ingest_observations(conn, clock, Actor(), "US_10Y", [row])
            self.assertEqual(33, validation_result(conn)["checks"]["macro_missing_series"])
            other = connect(Path(tmp) / "macro-only.sqlite3")
            self.addCleanup(other.close)
            initialize(other)
            for sid in macro:
                ingest_observations(other, clock, Actor(), sid, [row])
            self.assertEqual("ok", validation_result(other)["status"])
            import_release(other, clock, SID, URL, sample(), verified=True)
            self.assertEqual("ok", validation_result(other)["status"])
