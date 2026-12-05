from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

try:
    from fastapi.testclient import TestClient
    from investment_ledger.web.app import create_app
    WEB_AVAILABLE = True
except ImportError:  # pragma: no cover
    WEB_AVAILABLE = False

from investment_ledger.app.ports import Actor, FixedClock
from investment_ledger.db import connect, initialize
from investment_ledger.macro_data import ingest_observations


@unittest.skipUnless(WEB_AVAILABLE, "web extra not installed")
class MacroWebTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = self.root / "ledger.sqlite3"
        conn = connect(self.db)
        initialize(conn)
        ingest_observations(
            conn,
            FixedClock(datetime(2026, 10, 25, tzinfo=timezone.utc)),
            Actor("web-test"),
            "US_10Y",
            [{
                "period_end": "2026-10-20",
                "revision": 0,
                "value": "4.25",
                "published_at": "2026-10-20T08:00:00+00:00",
                "known_at": "2026-10-20T09:00:00+00:00",
                "source_record_id": "web-us10y",
                "source_name": "synthetic",
                "unit": "percent",
                "verification_status": "verified",
            }],
        )
        conn.close()
        self.app = create_app(
            db_path=self.db,
            host="127.0.0.1",
            port=8787,
            bootstrap_token="macro-web-token",
            secret_path=self.root / "web-secret",
        )
        self.client = TestClient(self.app)
        self.client.headers.update({"host": "127.0.0.1:8787"})

    def tearDown(self) -> None:
        self.client.close()
        self.tmp.cleanup()

    def login(self) -> None:
        response = self.client.post("/api/v1/session", json={"token": "macro-web-token"})
        self.assertEqual(200, response.status_code, response.text)
        self.client.headers["X-CSRF-Token"] = response.json()["csrf_token"]

    def test_research_views_are_authenticated_and_read_only(self):
        routes = ("/api/v1/research/data-health", "/api/v1/research/companies/600887.SH", "/api/v1/research/industries/aluminum",
                  "/api/v1/research/industries/grid", "/research/aluminum", "/research/grid",
                  "/research/consumer", "/api/v1/research/industries/consumer")
        for route in routes:
            self.assertEqual(401, self.client.get(route).status_code)
        self.login()
        before = sqlite_count(self.db, "audit_log")
        for route in routes:
            response = self.client.get(route, params={"as_of": "2026-01-01"})
            self.assertEqual(200, response.status_code, response.text)
            self.assertNotIn("account_id", response.text)
            self.assertEqual(405, self.client.post(route).status_code)
        consumer = self.client.get("/research/consumer", params={"as_of": "2027-01-01"})
        self.assertIn("乳制品", consumer.text)
        self.assertIn("伊利股份", consumer.text)
        self.assertNotIn("海兴电力", consumer.text)
        self.assertEqual(404, self.client.get("/research/other").status_code)
        self.assertEqual(before, sqlite_count(self.db, "audit_log"))

    def test_macro_routes_require_authentication(self) -> None:
        response = self.client.get("/api/v1/macro/series")
        self.assertEqual(401, response.status_code)

    def test_macro_routes_are_read_only_and_return_stable_json(self) -> None:
        self.login()
        before = sqlite_count(self.db, "analysis_observations")
        for path in (
            "/api/v1/macro/series",
            "/api/v1/macro/series/US_10Y?as_of=2026-10-20",
            "/api/v1/macro/state?as_of=2026-10-20",
            "/api/v1/macro/transmission?market=A_SHARE&as_of=2026-10-20",
            "/api/v1/macro/scenarios",
        ):
            response = self.client.get(path)
            self.assertEqual(200, response.status_code, path)
            self.assertNotIn("account_id", json.dumps(response.json()))
        latest = self.client.get("/api/v1/macro/series/US_10Y?as_of=2026-10-20").json()
        self.assertEqual("4.25", latest["observations"][0]["value"])
        self.assertEqual(before, sqlite_count(self.db, "analysis_observations"))


def sqlite_count(path: Path, table: str) -> int:
    conn = connect(path)
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        conn.close()


if __name__ == "__main__":
    unittest.main()
