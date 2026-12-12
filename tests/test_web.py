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

    def test_company_pool_queue_requires_login_and_respects_cutoff(self):
        from datetime import datetime, timezone
        from contextlib import closing
        from investment_ledger.research_pools import preview, save
        doc, receipt = preview(json.dumps({
            "pool": "fixture", "version": 1, "source": "fixture document",
            "members": [{"exchange": "HKEX", "code": "1", "name": "synthetic issuer",
                         "group": "reserve", "stage": "draft"}],
        }))
        with closing(connect(self.db_path)) as conn:
            save(conn, doc, receipt, datetime(2025, 1, 1, tzinfo=timezone.utc))
        route = "/research/pools"
        self.assertEqual(401, self.client.get(route).status_code)
        self.login()
        page = self.client.get(route + "?as_of=2025-01-02")
        self.assertEqual(200, page.status_code)
        self.assertIn("HKEX 00001", page.text)
        self.assertIn("草稿", page.text)
        self.assertNotIn("synthetic issuer", self.client.get(route + "?as_of=2024-12-31").text)

    def test_synthetic_opportunity_entry_points(self):
        payload = (Path(__file__).parents[1] / "examples/synthetic/research/scenarios.json").read_text()
        self.assertEqual(401, self.client.get("/research/opportunities").status_code)
        self.login()
        html = self.client.post("/research/opportunities", data={"comparison": payload})
        self.assertEqual(200, html.status_code)
        self.assertIn("HKEX 00001", html.text)
        response = self.client.post("/api/v1/research/opportunities", json=json.loads(payload))
        self.assertEqual(200, response.status_code)
        self.assertIsNone(response.json()[2]["margin"])

    def test_research_input_validation_matches_cli(self):
        self.login()
        fixture = (Path(__file__).parents[1] / "examples/synthetic/research/scenarios.json").read_text()
        invalid = ['{"as_of":"duplicate",' + fixture[1:], '{"extra":NaN,' + fixture[1:]]
        for raw in invalid:
            form = self.client.post("/research/opportunities", data={"comparison": raw})
            api = self.client.post("/api/v1/research/opportunities", content=raw,
                                   headers={"content-type": "application/json"})
            self.assertEqual(400, form.status_code)
            self.assertEqual(400, api.status_code)
            self.assertEqual("invalid_comparison", api.json()["code"])

    def test_local_review_visibility_and_demo_isolation(self):
        from contextlib import closing
        from datetime import datetime, timezone
        from investment_ledger.research_cycle import collect
        from investment_ledger.research_pools import preview, save
        root = Path(__file__).parents[1] / "examples/synthetic/research"
        now = datetime(2025, 1, 4, tzinfo=timezone.utc)
        with closing(connect(self.db_path)) as conn:
            doc, receipt = preview((root / "pool.json").read_text())
            save(conn, doc, receipt, now)
            collect(conn, (root / "announcement.json").read_text(), FixedClock(now))
        route = "/research/reviews"
        self.assertEqual(401, self.client.get(route).status_code)
        self.login()
        self.assertIn("Fixture Component A", self.client.get(route).text)
        self.assertNotIn("Fixture Component A", self.client.get(route + "?as_of=2025-01-03").text)
        for mode in ({"demo": True}, {"allow_remote": True}):
            app = create_app(db_path=self.db_path, read_only=True, bootstrap_token=self.TOKEN, **mode)
            with TestClient(app, base_url="http://127.0.0.1:8787") as client:
                client.post("/api/v1/session", json={"token": self.TOKEN}).raise_for_status()
                self.assertNotIn('href="/research/pools', client.get("/research").text)
                for path in ("/research/pools", route):
                    self.assertEqual(404, client.get(path).status_code)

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

    def seed_watchlist(self):
        folder = self.root / "journal" / "watchlists"
        folder.mkdir(parents=True)
        path = folder / "sample-watchlist-2026-01-02.md"
        path.write_text("""---
title: 合成专题
updated: 2026-01-02
available_at: 2026-01-02T16:00:00+08:00
---
## 股票池漏斗
| 优先级 | 标的 | 研究分类 | 证据截止日期 | 核心逻辑与待核查问题 | 状态 | 下次复核 |
|---|---|---|---|---|---|---|
| S-01 | 合成甲 `002001` | 成长 | 未核查 | 订单 <script> | 观察 | 2026-01-09 |
| A-02 | 合成乙 `00100.HK` | 成长 | 未核查 | 回款 | 观察 | 2026-01-09 |
## 产业链观察分组
| 分组 | 成员 |
|---|---|
| 组一 | 合成甲、合成乙 |
## 催化与证伪
| 假设 | 反例 |
|---|---|
| 放量 | 退单 |
""", encoding="utf-8")
        return path

    def test_research_overview_separates_rules_from_observations(self):
        self.seed_watchlist()
        self.assertEqual(401, self.client.get("/research").status_code)
        self.login()
        self.assertIn('href="/research"', self.client.get("/").text)
        page = self.client.get("/research?as_of=2026-12-11")
        self.assertEqual(200, page.status_code)
        for label in ("3 个行业", "3 个细分板块", "8 家公司", "中国飞鹤", "有色金属", "电网设备",
                      "6 类通用模板", "科技成长", "复核条件", "合成专题", "初筛未核验",
                      "尚无观测期", "同口径终端零售销量", "/research/grid?as_of="):
            self.assertIn(label, page.text)

    def test_research_overview_selects_historical_edition(self):
        self.login()
        early = self.client.get("/research?as_of=2026-12-04")
        self.assertIn("尚无生效的行业研究框架", early.text)
        self.assertNotIn("伊利股份", early.text)
        first = self.client.get("/research?as_of=2026-12-05T05:24:00Z")
        self.assertIn("7 家公司", first.text)
        self.assertIn("伊利股份", first.text)
        self.assertNotIn("中国飞鹤", first.text)

    def test_review_board_separates_local_groups_and_historical_coverage(self):
        source = self.seed_watchlist()
        source.rename(source.with_name("consumer-electronics-watchlist-2026-01-02.md"))
        topic = source.with_name("consumer-electronics-watchlist-2026-01-02.md")
        topic.write_text(topic.read_text().replace("组一", "光学与视觉"))
        self.assertEqual(401, self.client.get("/api/v1/research/overview").status_code)
        self.login()
        earlier = self.client.get("/research?as_of=2026-12-11")
        self.assertNotIn("预研方向", earlier.text)
        self.assertNotIn('href="/research/electronics', earlier.text)
        self.assertEqual(404, self.client.get("/research/electronics?as_of=2026-12-11").status_code)
        page = self.client.get("/research?as_of=2026-12-13")
        for value in ("4 个行业", "8 个细分板块", "专题观察 2 只", "0 / 25", "复核清单", "预研方向"):
            self.assertIn(value, page.text)
        api = self.client.get("/api/v1/research/overview?as_of=2026-12-13")
        self.assertEqual(8, api.json()["company_count"])
        self.assertNotIn("合成甲", api.text)
        self.assertEqual(405, self.client.post("/api/v1/research/overview").status_code)
        page = self.client.get("/research/electronics?as_of=2026-12-13&segment=optics")
        for value in ("合成甲", "合成乙", "镜头与模组出货", "待取证", "估值前提", "风险检查", "缺产品年报"):
            self.assertIn(value, page.text)
        self.assertNotIn("量产转换", page.text)
        self.assertNotIn("合成甲", self.client.get("/research/grid?as_of=2026-12-13").text)

    def test_private_topic_visible_only_after_registration(self):
        self.seed_watchlist()
        path = "/research/watchlist/sample"
        self.assertEqual(401, self.client.get(path).status_code)
        self.login()
        for entry in ("/", "/research", "/research/consumer", "/research/aluminum"):
            self.assertNotIn("合成专题", self.client.get(entry, params={"as_of": "2026-01-01"}).text)
            page = self.client.get(entry, params={"as_of": "2026-01-02"})
            self.assertIn(path + "?as_of=2026-01-02", page.text)
        before = self.client.get(path, params={"as_of": "2026-01-02T07:59:59Z"})
        self.assertEqual(404, before.status_code)
        page = self.client.get(path, params={"as_of": "2026-01-02T08:00:00Z"})
        self.assertEqual(200, page.status_code)
        for value in ("合成专题", "未核验", "组一", "退单", "2026-01-09", "订单 &lt;script&gt;",
                      "/api/v1/research/companies/002001.SZ", "/api/v1/research/companies/00100.HK"):
            self.assertIn(value, page.text)
        self.assertNotIn("订单 <script>", page.text)
        self.assertIn("已到期", self.client.get(path, params={"as_of":"2026-01-10"}).text)
        self.assertEqual([], self.client.get("/api/v1/research/evidence").json())

    def test_private_topic_uses_visible_edition_and_ignores_invalid_files(self):
        source = self.seed_watchlist()
        newer = source.with_name("sample-watchlist-2026-01-05.md")
        newer.write_text(source.read_text().replace("合成专题", "修订专题").replace("2026-01-02", "2026-01-05"))
        self.login()
        path = "/research/watchlist/sample"
        self.assertIn("合成专题", self.client.get(path, params={"as_of":"2026-01-03"}).text)
        self.assertIn("修订专题", self.client.get(path, params={"as_of":"2026-01-06"}).text)
        newer.write_text("invalid")
        source.unlink()
        source.symlink_to(self.root / "web-secret")
        self.assertEqual(404, self.client.get(path).status_code)
        self.assertEqual(200, self.client.get("/").status_code)

    def test_demo_does_not_load_private_topics(self):
        self.seed_watchlist()
        app = create_app(db_path=self.db_path, demo=True, bootstrap_token=self.TOKEN)
        with TestClient(app, base_url="http://127.0.0.1:8787") as client:
            client.post("/api/v1/session", json={"token": self.TOKEN})
            self.assertNotIn("合成专题", client.get("/").text)
            self.assertNotIn("合成专题", client.get("/research").text)
            self.assertEqual(404, client.get("/research/watchlist/sample").status_code)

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
