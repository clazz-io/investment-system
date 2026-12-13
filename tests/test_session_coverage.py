"""End-to-end synthetic Friday through Monday, never an actual exchange calendar."""

from contextlib import redirect_stdout
from io import StringIO
import json
from uuid import uuid4

from investment_ledger.app.errors import AppError
from investment_ledger.cli import main
from investment_ledger.research_recovery import validate
from scripts.cockpit_demo import cli, now
from tests.test_valuation_dependencies import ResearchCase
from tests.test_web import WEB_DEPS_AVAILABLE
import unittest

WEEKEND = ["2025-01-04", "2025-01-05"]
MONDAY = "2025-01-06"
CLOSE = MONDAY + "T08:00:00Z"


class SessionCoverage(ResearchCase):
    def calendar(
        self, ex="SZSE", opened=1, close="15:00:00", status="verified", source="fixture", day=MONDAY
    ):
        path = self.path.with_suffix(".csv")
        path.write_text(f"exchange,trade_date,is_open,session_close_at\n{ex},{day},{opened},{close}\n")
        with redirect_stdout(StringIO()):
            code = main(
                [
                    "import-calendar",
                    "--db",
                    str(self.path),
                    "--file",
                    str(path),
                    "--source",
                    source,
                    "--verification-status",
                    status,
                ]
            )
        self.assertFalse(code)

    def request(self, hk=False, through=CLOSE, closed=True):
        at = "2025-01-03T08:00:00Z" if hk else "2025-01-03T07:00:00Z"
        q = dict(
            self.h if hk else self.a,
            quote_at=at,
            coverage_until=through,
            closed_dates=WEEKEND + ([MONDAY] if closed else []),
        )
        if hk:
            q["fx"] = dict(q["fx"], rate_at=at)
        return q

    def issue(self, name, body):
        path = self.path.with_suffix(".json")
        path.write_text(json.dumps(body))
        args = (name, "--db", self.path, "--input", path)
        p = cli(*args)
        return cli(*args, "--confirm", p["confirmation_digest"], "--key", uuid4().hex)["ref"]

    def full_chain(self, q):
        ref = self.issue("market-import", q)
        self.issue(
            "verify",
            dict(kind="market", id=ref["object_id"], version=1, outcome="verified", reason="fixture"),
        )
        v = dict(
            self.fixture(14), security_id=q["security_id"], valuation_at=q["coverage_until"], as_of=now()
        )
        run = self.issue("valuation-run", v)
        return next(r for r in cli("valuation-list", "--db", self.path) if r["ref"] == run)

    def test_closed_dates_cannot_override_verified_open_day(self):
        self.calendar()
        with self.assertRaisesRegex(ValueError, "calendar|session"):
            self.full_chain(self.request())

    def test_unverified_or_missing_weekday_cannot_prove_closure(self):
        for verified in (None, "unverified"):
            if verified:
                self.calendar(opened=0, close="", status=verified)
            with self.subTest(calendar=verified), self.assertRaisesRegex(ValueError, "calendar|session"):
                self.full_chain(self.request())

    def test_weekend_and_verified_holiday(self):
        q = self.request(through="2025-01-05T10:00:00Z", closed=False)
        row = self.full_chain(q)
        self.assertEqual("20", row["data"]["result"]["metrics"]["security_pe_basic"])
        self.calendar("HKEX", 0, "", source="holiday")
        row = self.full_chain(self.request(hk=True))
        self.assertEqual("10", row["data"]["result"]["metrics"]["security_pe_basic"])

    def test_calendar_separation_and_conflicting_sources(self):
        self.calendar("HKEX", 0, "", source="special-closure")
        self.calendar()
        self.assertEqual("10", self.preview_after_quote(self.request(hk=True)))
        with self.assertRaisesRegex(AppError, "calendar|session"):
            self.market(self.request())
        self.calendar("HKEX", 1, "16:00:00", source="another")
        self.calendar("HKEX", 0, "", source="special-closure")
        with self.assertRaisesRegex(AppError, "conflict"):
            self.market(self.request(hk=True))

    def test_first_versioned_import_keeps_independent_legacy_source(self):
        with self.c:
            self.c.execute(
                "INSERT INTO exchange_calendar(exchange, trade_date, is_open, session_close_at,"
                " source, verification_status) VALUES ('SZSE', ?, 1, '15:00', 'legacy', 'verified')",
                (MONDAY,),
            )
        self.calendar(opened=0, close="", source="second")
        with self.assertRaisesRegex(AppError, "conflict"):
            self.market(self.request())
        self.calendar(opened=0, close="", source="legacy")
        self.assertEqual("20", self.preview_after_quote(self.request()))

    def preview_after_quote(self, q):
        self.market(q)
        return self.preview(security_id=q["security_id"], valuation_at=q["coverage_until"])["metrics"][
            "security_pe_basic"
        ]

    def test_half_day_is_complete_at_local_noon(self):
        self.calendar("HKEX", 1, "12:00:00+08:00")
        for t in ["04:00:00", "05:00:00"]:
            with self.subTest(t=t), self.assertRaisesRegex(AppError, "session|calendar"):
                self.market(self.request(True, MONDAY + "T" + t + "Z", False))
        self.assertEqual("10", self.preview_after_quote(self.request(True, MONDAY + "T03:59:59Z", False)))

    def test_calendar_revision_between_import_and_verification(self):
        self.calendar(opened=0, close="")
        ref = self.market(self.request(), verified=False)
        self.calendar()
        with self.assertRaisesRegex(AppError, "calendar|session"):
            self.verify(ref)

    def test_calendar_revision_after_confirmation_keeps_history(self):
        self.calendar(opened=0, close="")
        old = self.full_chain(self.request())
        cutoff = now()
        self.calendar()
        self.assertIsNone(self.preview(valuation_at=CLOSE)["metrics"]["security_pe_basic"])
        self.assertEqual("50", self.preview(valuation_at=CLOSE)["metrics"]["cash_after_capex"])
        self.assertEqual(old, self.row(at=cutoff, index=-1))
        self.assertEqual(
            "20", self.preview(valuation_at=CLOSE, as_of=cutoff)["metrics"]["security_pe_basic"]
        )
        self.assertEqual(5, validate(self.c)["runs"])

    @unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra")
    def test_calendar_revision_reaches_cli_api_and_web(self):
        from fastapi.testclient import TestClient
        from investment_ledger.web.app import create_app

        self.calendar(opened=0, close="")
        self.full_chain(self.request())
        self.calendar()
        rows = cli("valuation-list", "--db", self.path)
        self.assertIn("calendar_changed", rows[-1]["limitations"])
        app = create_app(db_path=self.path, bootstrap_token="synthetic", read_only=True)
        with TestClient(app, base_url="http://127.0.0.1:8787") as c:
            c.post("/api/v1/session", json={"token": "synthetic"}).raise_for_status()
            self.assertEqual(rows, c.get("/api/v1/research/valuations").json())
            page = c.get("/research/companies/" + self.a["security_id"])
            self.assertIn("交易日历变更", page.text)
            self.assertNotEqual(200, c.post("/api/v1/research/valuations", json={}).status_code)

    def test_current_market_expires_at_next_documented_close(self):
        from datetime import datetime, timedelta

        quoted = datetime.fromisoformat(self.h["quote_at"])
        next_day = quoted + timedelta(days=1)
        while next_day.weekday() >= 5:
            next_day += timedelta(days=1)
        self.calendar("HKEX", 1, "12:00", day=next_day.date().isoformat())
        close = next_day.replace(hour=4)
        current = self.row(at=close)["metric_status"]
        self.assertFalse(current["issuer_blended_pe"]["usable"])
        self.assertTrue(current["security_pe_basic"]["usable"])
        self.assertTrue(current["gross_margin"]["usable"])

    def test_calendar_witness_and_unchanged_reimport(self):
        self.calendar(opened=0, close="")
        q = self.request()
        ref = self.market(q)
        self.calendar(opened=0, close="")
        self.assertEqual("20", self.preview(valuation_at=CLOSE)["metrics"]["security_pe_basic"])
        from investment_ledger.research_store import Book

        coverage = Book(self.c, now()).exact(ref)["data"]["calendar_evidence"]
        self.assertEqual("weekend", coverage[WEEKEND[0]]["status"])
        self.assertEqual(1, coverage[MONDAY]["calendar_ref"]["version"])

    @unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra")
    def test_opportunity_page_discerns_partial_market_gaps(self):
        from fastapi.testclient import TestClient
        from investment_ledger.web.app import create_app

        self.market(dict(self.h, price="22"))
        app = create_app(db_path=self.path, bootstrap_token="synthetic", read_only=True)
        with TestClient(app, base_url="http://127.0.0.1:8787") as c:
            c.post("/api/v1/session", json={"token": "synthetic"}).raise_for_status()
            page = c.get("/research/opportunities").text
            self.assertIn("集团总市值", page)
            self.assertIn("证券基本 PE · 可用", page)
            self.assertIn("集团混合 PE · 待复核", page)
            self.assertIn("同一时点收盘价冲突", page)

    @unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra")
    def test_next_weekday_unknown_session(self):
        from datetime import datetime, timedelta
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from investment_ledger.app.ports import FixedClock
        from investment_ledger.research_store import Book
        from investment_ledger.web.app import create_app

        t = datetime.fromisoformat(self.a["quote_at"]) + timedelta(days=1)
        while t.weekday() > 4:
            t += timedelta(days=1)
        t = t.replace(hour=10, minute=0, second=0, microsecond=0)
        self.assertEqual(0, self.c.execute("SELECT COUNT(*) FROM exchange_calendar").fetchone()[0])
        self.assertFalse(Book(self.c, now()).rows("calendar_session"))
        with patch("investment_ledger.web.app.SystemClock", return_value=FixedClock(t)):
            app = create_app(db_path=self.path, bootstrap_token="fixture", read_only=True)
        c = self.enterContext(TestClient(app, base_url="http://127.0.0.1:8787"))
        c.post("/api/v1/session", json={"token": "fixture"}).raise_for_status()
        r = c.get("/api/v1/research/valuations", params={"as_of": t.isoformat()})
        r.raise_for_status()
        first = [v for v in r.json() if v["data"]["analysis_level"] == "L1"]
        self.assertEqual(2, len(first))
        self.assertTrue(all(v["metric_status"]["gross_margin"]["usable"] for v in first))
        prices = [v["metric_status"]["security_pe_basic"]["usable"] for v in first]
        self.assertEqual([False, False], prices, "No proof the previous close is still current")
        with patch("investment_ledger.cockpit_cli.SystemClock", return_value=FixedClock(t)):
            rows = cli("valuation-list", "--db", self.path, "--as-of", t.isoformat())
        self.assertEqual(r.json(), rows)
        cards = c.get("/api/v1/research/opportunity-list", params={"unique": True, "order": "pe"})
        self.assertEqual([None, None], [v["pe"] for v in cards.json()["cards"]])
        page = c.get("/research/companies/" + self.a["security_id"])
        self.assertIn("日历或报价待核对", page.text)
        previous = c.get("/api/v1/research/valuations", params={"as_of": self.summary["before"]})
        self.assertTrue(all(v["metric_status"]["security_pe_basic"]["usable"] for v in previous.json()))


    def test_missing_session_earliest_close_and_verified_exception(self):
        from datetime import datetime, timedelta

        day = datetime.fromisoformat(self.h["quote_at"]) + timedelta(days=1)
        while day.weekday() > 4:
            day += timedelta(days=1)
        noon = day.replace(hour=4)
        def pe(at, index):
            return self.row(at=at, index=index)["metric_status"]["security_pe_basic"]["usable"]
        self.assertTrue(pe(noon - timedelta(seconds=1), 1))
        self.assertFalse(pe(noon, 1))
        self.assertTrue(pe(noon, 0))
        self.assertFalse(pe(day.replace(hour=7), 0))
        self.calendar("HKEX", 1, "16:00", day=day.date().isoformat())
        self.assertTrue(pe(noon, 1))
        self.assertFalse(pe(day.replace(hour=8), 1))
        self.calendar("SZSE", 0, "", day=day.date().isoformat())
        self.assertTrue(pe(day.replace(hour=10), 0))
