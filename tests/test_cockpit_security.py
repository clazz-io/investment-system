import unittest

from investment_ledger.app import audit
from investment_ledger.app.uow import write_unit
from investment_ledger.db import account_reference
from investment_ledger.research_pools import preview, read_json
from tests.test_app import AppFixture
from tests.test_web import WEB_DEPS_AVAILABLE

if WEB_DEPS_AVAILABLE:
    from fastapi.testclient import TestClient

    from investment_ledger.web.app import create_app


class Budgets(unittest.TestCase):
    def test_untrusted_inputs(self):
        for raw in ("[" * 40 + "]" * 40, '{"a":1,"a":0}', "NaN", "1e10000"):
            with self.assertRaises(ValueError):
                read_json(raw)
        with self.assertRaisesRegex(ValueError, "1000"):
            preview('{"pool":"p","version":1,"source":"s","members":[' + ",".join(["{}"] * 1001) + "]}")


@unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra")
class Privacy(AppFixture):
    def client(self, **config):
        app = create_app(db_path=self.db_path, bootstrap_token="fixture", **config)

        @app.get("/unexpected")
        def unsafe():
            return "PRIVATE_SENTINEL"

        client = TestClient(app, base_url="https://127.0.0.1:8787")
        self.addCleanup(client.close)
        client.post("/api/v1/session", json={"token": "fixture"}).raise_for_status()
        return client

    def test_direct_private_endpoints(self):
        self.seed_verified_snapshot()
        with write_unit(self.conn):
            audit.record(
                self.conn,
                actor=self.actor,
                action="research.review",
                subject_type="review",
                subject_id="1",
                detail={"note": "PRIVATE_SENTINEL"},
                occurred_at=self.clock.now().isoformat(),
            )
        ref = account_reference("a1")
        self.assertIn("PRIVATE_SENTINEL", self.client().get("/api/v1/audit").text)
        for params in [dict(allow_remote=True, remote_accounts=(ref,)), dict(demo=True)]:
            client = self.client(**params)
            for path in (
                "/api/v1/audit",
                "/api/v1/audit/verify",
                "/research/pools",
                "/unexpected",
                "/api/v1/dashboard?as_of=bad",
                "/api/v1/meta",
                "/research/reviews",
                "/reports/foo",
                "/api/v1/research/evidence",
                f"/portfolio/{ref}",
                "/api/v1/summary?account=other",
            ):
                res = client.get(
                    path, headers={"X-Forwarded-For": "127.0.0.1", "X-Forwarded-Host": "localhost"}
                )
                self.assertEqual(res.status_code, 404, path)
                self.assertNotIn("PRIVATE_SENTINEL", res.text)
                self.assertEqual("no-store", res.headers["Cache-Control"])
            if params.get("allow_remote"):
                row = client.get("/api/v1/summary", params={"account": ref}).json()
                self.assertEqual(set(row), {"account", "snapshot_date", "verified"})
                self.assertEqual(row["account"], ref)

    def test_post_boundary(self):
        client = self.client()
        url = "/api/v1/research/opportunities"
        self.assertEqual(403, client.post(url, json={}).status_code)
        self.assertEqual(403, client.post(url, headers={"origin": "null"}).status_code)
        self.assertEqual(413, client.post(url, content=b"a" * (2**21 + 1)).status_code)
        self.assertEqual(
            400, client.post("/api/v1/session", content='{"token":"x","token":"fixture"}').status_code
        )

    def test_explicit_form_csrf_and_untrusted_credentials(self):
        from pathlib import Path

        p = (Path(__file__).resolve().parents[1] / "examples/synthetic/research/scenarios.json").read_text()
        client = self.client()
        url = "/research/opportunities"
        self.assertEqual(403, client.post(url, data={"comparison": p}).status_code)
        data = dict(comparison=p, csrf=client.cookies["ledger_csrf"])
        self.assertEqual(200, client.post(url, data=data).status_code)
        self.assertEqual(
            403, client.post(url, data=data, headers={"origin": "https://evil.invalid"}).status_code
        )
        other = self.client(allow_remote=True, remote_accounts=(account_reference("a1"),))
        other.cookies.clear()
        other.cookies.update(client.cookies)
        self.assertEqual(
            401, other.get("/api/v1/summary", params={"account": account_reference("a1")}).status_code
        )

    def test_local_cockpit_can_be_disabled(self):
        client = self.client(disable_cockpit=True)
        for url in [
            "/research/pools",
            "/research/opportunities",
            "/api/v1/research/cockpit",
            "/api/v1/research/valuations",
            "/research/companies/test",
            "/research/reviews",
        ]:
            self.assertEqual(404, client.get(url).status_code)
        self.assertEqual(200, client.get("/api/v1/meta").status_code)
        self.assertNotIn("研究机会", client.get("/").text)
