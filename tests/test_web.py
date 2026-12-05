from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from importlib.util import find_spec
from pathlib import Path

WEB_DEPS_AVAILABLE = all(
    find_spec(name) is not None for name in ("fastapi", "httpx", "itsdangerous", "jinja2")
)
if WEB_DEPS_AVAILABLE:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from investment_ledger.web.app import create_app
    from investment_ledger.web.security import (
        SessionManager,
        TokenFile,
        host_allowed,
        load_signing_key,
    )

from investment_ledger.app import audit
from investment_ledger.app.uow import write_unit
from investment_ledger.app.ports import Actor, FixedClock
from investment_ledger.db import SCHEMA_VERSION, connect, initialize

from tests.test_app import AppFixture


@unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra not installed")
class WebConsoleTests(AppFixture):
    TOKEN = "test-bootstrap-token"

    def setUp(self) -> None:
        super().setUp()
        if not WEB_DEPS_AVAILABLE:
            return
        self.seed_verified_snapshot()
        with write_unit(self.conn):
            audit.record(
                self.conn,
                actor=Actor("tester"),
                action="test.action",
                subject_type="thing",
                subject_id="1",
                occurred_at="2026-10-16T00:00:00+00:00",
                detail={"k": "v"},
            )
        self.conn.close()
        self.app: FastAPI = create_app(
            db_path=self.db_path,
            host="127.0.0.1",
            port=8787,
            bootstrap_token=self.TOKEN,
            secret_path=self.root / "web-secret",
        )
        self.client = TestClient(self.app)
        self.client.headers.update({"host": "127.0.0.1:8787"})

    def tearDown(self) -> None:
        if WEB_DEPS_AVAILABLE:
            self.client.close()
        self.tmp.cleanup()

    def login(self) -> None:
        response = self.client.post("/api/v1/session", json={"token": self.TOKEN})
        self.assertEqual(200, response.status_code, response.text)
        csrf = response.json()["csrf_token"]
        self.client.headers["X-CSRF-Token"] = csrf

    def test_healthz_is_public_and_reports_schema(self) -> None:
        response = self.client.get("/healthz")
        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertEqual("ok", payload["status"])
        self.assertEqual(SCHEMA_VERSION, payload["schema_version"])
        self.assertTrue(payload["db_ok"])
        self.assertFalse(payload["read_only"])

    def test_unknown_host_is_rejected(self) -> None:
        response = self.client.get("/healthz", headers={"host": "evil.example.com"})
        self.assertEqual(403, response.status_code)
        self.assertEqual("forbidden_origin", response.json()["code"])

    def test_read_endpoints_require_session(self) -> None:
        for path in ("/api/v1/meta", "/api/v1/dashboard", "/api/v1/data-health"):
            response = self.client.get(path)
            self.assertEqual(401, response.status_code, path)

    def test_wrong_token_is_rejected(self) -> None:
        response = self.client.post("/api/v1/session", json={"token": "nope"})
        self.assertEqual(401, response.status_code)

    def test_meta_uses_opaque_account_refs(self) -> None:
        self.login()
        response = self.client.get("/api/v1/meta")
        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertEqual(1, len(payload["accounts"]))
        account = payload["accounts"][0]
        self.assertTrue(account["ref"].startswith("acc_"))
        # the raw broker account id must never leak into API payloads
        self.assertNotIn("a1", json.dumps(payload))

    def test_dashboard_contract_amounts_are_strings(self) -> None:
        self.login()
        response = self.client.get("/api/v1/dashboard")
        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertIn(payload["permissions"]["active_attack"],
                      {"allowed", "conditional", "blocked", "unknown"})
        self.assertIn(payload["health"]["status"],
                      {"green", "yellow", "red", "unknown"})
        risk = payload["risk"]
        self.assertIsNotNone(risk)
        if risk["net_asset"] is not None:
            self.assertIsInstance(risk["net_asset"], str)
        for position in payload["positions"]:
            self.assertIsInstance(position["quantity"], str)

    def test_data_health_lists_issues_with_codes(self) -> None:
        self.login()
        response = self.client.get("/api/v1/data-health")
        self.assertEqual(200, response.status_code)
        payload = response.json()
        all_codes = {issue["code"] for issue in payload.get("issues", [])}
        self.assertIn("universe_missing", all_codes)

    def test_validation_and_audit_endpoints(self) -> None:
        self.login()
        validation = self.client.get("/api/v1/validation")
        self.assertEqual(200, validation.status_code)
        self.assertIn("status", validation.json())
        audit_response = self.client.get("/api/v1/audit")
        self.assertEqual(200, audit_response.status_code)
        entries = audit_response.json()["entries"]
        self.assertGreaterEqual(len(entries), 1)
        verify = self.client.get("/api/v1/audit/verify")
        self.assertEqual(200, verify.status_code)
        self.assertTrue(verify.json()["ok"])

    def test_positions_endpoint_404_for_unknown_ref(self) -> None:
        self.login()
        response = self.client.get("/api/v1/accounts/acc_deadbeef/positions")
        self.assertEqual(404, response.status_code)
        self.assertEqual("not_found", response.json()["code"])

    def test_pages_render(self) -> None:
        self.login()
        for path in ("/", "/data"):
            response = self.client.get(path)
            self.assertEqual(200, response.status_code, path)
            self.assertIn("投资账本", response.text)
        meta = self.client.get("/api/v1/meta").json()
        ref = meta["accounts"][0]["ref"]
        response = self.client.get(f"/portfolio/{ref}")
        self.assertEqual(200, response.status_code)

    def test_security_headers_present(self) -> None:
        self.login()
        response = self.client.get("/api/v1/meta")
        self.assertEqual("nosniff", response.headers["X-Content-Type-Options"])
        self.assertEqual("DENY", response.headers["X-Frame-Options"])
        self.assertIn("default-src 'self'", response.headers["Content-Security-Policy"])
        self.assertEqual("no-store", response.headers["Cache-Control"])

    def test_login_page_renders_without_session(self) -> None:
        response = self.client.get("/login")
        self.assertEqual(200, response.status_code)
        self.assertIn("bootstrap token", response.text.lower())

    def test_login_page_serves_its_stylesheet_and_scripts(self) -> None:
        page = self.client.get("/login")
        self.assertEqual(200, page.status_code)
        for asset in ("style.css", "app.js", "login.js"):
            with self.subTest(asset=asset):
                path = f"/static/{asset}"
                self.assertIn(path, page.text)
                response = self.client.get(path)
                self.assertEqual(200, response.status_code)
                self.assertTrue(response.content)

    def test_sector_board_page_and_api(self) -> None:
        from investment_ledger.analysis import analyze_all_sectors, register_sectors
        from decimal import Decimal

        conn = connect(self.db_path)
        try:
            register_sectors(
                conn,
                sectors=[
                    {"sector_id": "bench", "name": "宽基基准", "benchmark_id": None},
                    {"sector_id": "semi", "name": "半导体", "benchmark_id": "bench"},
                ],
                members=[{"sector_id": "bench", "symbol": symbol} for symbol in ("600001", "600002", "600003")]
                + [{"sector_id": "semi", "symbol": symbol} for symbol in ("688001", "688002", "688003")],
                taxonomy_version="v1",
                source="webtest",
                valid_from="2026-01-01",
            )
            for symbols, drift in ((("600001", "600002", "600003"), "0"),
                                   (("688001", "688002", "688003"), "0.01")):
                for symbol in symbols:
                    price = Decimal("10")
                    rows = []
                    for offset in range(30):
                        day = f"2026-09-{offset + 1:02d}"
                        rows.append((symbol, day, str(price), str(price), str(price), str(price), "10000"))
                        price = (price * (Decimal("1") + Decimal(drift))).quantize(Decimal("0.01"))
                    with conn:
                        conn.execute(
                            "INSERT INTO instruments(symbol, exchange, name) VALUES(?, 'SSE', ?) "
                            "ON CONFLICT(symbol) DO NOTHING", (symbol, symbol)
                        )
                        conn.executemany(
                            "INSERT INTO market_prices(symbol, trade_date, open, high, low, close, volume, source, adjustment) "
                            "VALUES(?, ?, ?, ?, ?, ?, ?, 'w', 'qfq') "
                            "ON CONFLICT(symbol, trade_date, adjustment) DO NOTHING", rows,
                        )
            analyze_all_sectors(
                conn, as_of="2026-09-30", known_at="2026-09-30T16:00:00+08:00",
                fundamentals={"semi": 1},
            )
        finally:
            conn.close()
        self.login()
        page = self.client.get("/sectors")
        self.assertEqual(200, page.status_code)
        self.assertIn("板块板", page.text)
        self.assertIn("半导体", page.text)
        payload = self.client.get("/api/v1/sectors").json()
        states = payload["states"]
        self.assertEqual(1, len(states))
        self.assertEqual("semi", states[0]["sector_id"])
        self.assertIn(states[0]["state"], {
            "main_uptrend", "high_divergence", "retreat_confirmed",
            "bottom_watch", "reversal_trial", "reversal_confirmed",
        })


@unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra not installed")
class SecurityUnitTests(unittest.TestCase):
    def test_token_file_creates_with_0600_and_is_stable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sub" / "web-token"
            token_file = TokenFile(path)
            first = token_file.ensure()
            second = token_file.ensure()
            self.assertEqual(first, second)
            self.assertEqual(0o600, path.stat().st_mode & 0o777)
            rotated = token_file.rotate()
            self.assertNotEqual(first, rotated)

    def test_session_roundtrip_and_csrf_mismatch(self) -> None:
        manager = SessionManager(b"test-key")
        cookie, csrf = manager.issue("local")
        self.assertEqual("local", manager.verify(cookie, csrf))
        self.assertIsNone(manager.verify(cookie, "wrong-csrf"))
        self.assertIsNone(manager.verify("tampered." + cookie, csrf))

    def test_host_allowlist(self) -> None:
        allowed = frozenset({"127.0.0.1:8787", "localhost:8787"})
        self.assertTrue(host_allowed("127.0.0.1:8787", allowed))
        self.assertFalse(host_allowed("10.0.0.1:8787", allowed))

    def test_signing_key_env_takes_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "secret"
            key = load_signing_key(path, env_value="env-secret")
            self.assertEqual(b"env-secret", key)
            self.assertFalse(path.exists())
            key2 = load_signing_key(path, env_value=None)
            self.assertNotEqual(b"env-secret", key2)
            self.assertEqual(key2, load_signing_key(path, env_value=None))


if __name__ == "__main__":
    unittest.main()
