"""Company detail must distinguish a saved judgment from its evidence at the cutoff."""

import re
import unittest
from datetime import datetime, timezone

from investment_ledger.app.commands.cockpit import command
from investment_ledger.app.ports import FixedClock
from investment_ledger.app.queries.cockpit import company
from investment_ledger.company_registry import viewpoints
from investment_ledger.research_store import Book, archive
from scripts.cockpit_demo import cli
from tests.test_app import AppFixture
from tests.test_web import WEB_DEPS_AVAILABLE


def at(hour):
    return datetime(2025, 1, 3, hour, tzinfo=timezone.utc)


class ThesisDisplay(AppFixture):
    def setUp(self):
        super().setUp()
        book = Book(self.conn, at(8))
        with self.conn:
            self.cid = book.add("company", dict(name="Fixture", status="unverified"))["object_id"]
        identity = self.evidence(b"synthetic identity")
        mapping = dict(
            exchange="SZSE",
            code="000001",
            status="verified",
            valid_from=at(8).isoformat(),
            share_class="A",
            economic_rights="equal_ordinary",
        )
        profile = dict(
            company_id=self.cid,
            name="Fixture",
            business="fixture",
            industry="ordinary_nonfinancial",
            evidence_id=identity["object_id"],
            reason="fixture",
            mappings=[mapping],
        )
        self.save("identity-review", 9, profile)
        self.sid = Book(self.conn, at(9)).rows("security_mapping")[0]["data"]["security_id"]
        self.proof = self.evidence(b"synthetic growth")
        self.thesis = self.save("thesis-import", 10, self.proposal(self.proof))
        self.page = "/research/companies/" + self.sid
        self.api = "/api/v1/research/company-profiles/" + self.sid

    def save(self, name, hour, payload, raw=None):
        args = dict(clock=FixedClock(at(hour)), raw=raw)
        preview = command(self.conn, name, payload, **args)
        digest = preview["confirmation_digest"]
        return command(self.conn, name, payload, confirm=digest, key=digest, **args)["ref"]

    def evidence(self, raw, hour=9, *, evidence_id=None):
        payload = dict(
            source="fixture", locator="p1", published_on="2025-01-02", known_at=at(8).isoformat()
        )
        if evidence_id is not None:
            payload["evidence_id"] = evidence_id
        ref = self.save("evidence-import", hour, payload, raw)
        if evidence_id is None:
            self.verify(ref, hour, "verified")
        return ref

    def verify(self, ref, hour, outcome):
        decision = dict(
            kind="evidence",
            id=ref["object_id"],
            version=ref["version"],
            outcome=outcome,
            reason="synthetic decision",
        )
        self.save("verify", hour, decision)

    def proposal(self, ref, hour=10, **changes):
        payload = dict(
            company_id=self.cid,
            status="supported",
            headline="Synthetic growth",
            horizon_months=36,
            formed_at=at(hour).isoformat(),
            review_due="2099-01-01",
            scope="consolidated",
            risks="competition",
            drivers="volume",
            reason="manual fixture",
            hypotheses=[dict(key="sales", claim="Growth", falsifier="Decline", materiality="high")],
            sources=[dict(id=ref["object_id"], key="sales", stance="support")],
        )
        return dict(payload, **changes)

    def client(self, **config):
        from fastapi.testclient import TestClient

        from investment_ledger.web.app import create_app

        app = create_app(db_path=self.db_path, bootstrap_token="fixture", read_only=True, **config)
        client = self.enterContext(TestClient(app, base_url="https://127.0.0.1:8787"))
        client.post("/api/v1/session", json={"token": "fixture"}).raise_for_status()
        return client

    def section(self, client, hour=None):
        params = {} if hour is None else {"as_of": at(hour).isoformat()}
        response = client.get(self.page, params=params)
        response.raise_for_status()
        # A revocation shown only in the separate list of originals is insufficient.
        section = response.text.split("投资逻辑与重大反例", 1)[1].split("</section>", 1)[0]
        return re.sub("<[^>]+>", "", section)

    @unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra")
    def test_revocation_next_to_saved_judgment_and_before_cutoff(self):
        self.verify(self.proof, 12, "revoked")
        client = self.client()
        latest = self.section(client)
        self.assertIn("关键证据已撤销", latest)
        self.assertIn("原判断：有证据支持", latest)
        self.assertIn("待人工复核", latest)
        past = self.section(client, 11)
        self.assertIn("原判断：有证据支持", past)
        self.assertIn("引用证据有效", past)
        self.assertNotIn("撤销", past)
        self.assertNotIn("待人工复核", past)
        for hour, expected in [(11, False), (12, True)]:
            cutoff = at(hour).isoformat()
            profile = client.get(self.api, params={"as_of": cutoff}).json()
            result = cli("company-profile", "--db", self.db_path, "--security", self.sid, "--as-of", cutoff)
            self.assertEqual(profile, result)
            self.assertIs(profile["theses"][0]["needs_review"], expected)

    def test_decision_changes_do_not_mutate_or_reapprove_the_frozen_proof(self):
        saved = Book(self.conn, at(10)).exact(self.thesis)
        self.verify(self.proof, 11, "conflict")
        self.verify(self.proof, 12, "rejected")
        self.verify(self.proof, 13, "verified")
        changes = self.conn.total_changes
        for hour, reason in [(10, None), (11, "conflict"), (12, "rejected"), (13, "verification_changed")]:
            with self.subTest(hour=hour):
                book = Book(self.conn, at(hour))
                (view,) = company(book, self.sid)["theses"]
                self.assertEqual(saved["data"], view["data"])
                self.assertEqual(self.thesis, view["ref"])
                issues = ["evidence_unverified"] if reason else []
                self.assertEqual(issues, view["issues"])
                # The portfolio freezes the compact projection, without company display fields.
                self.assertEqual([dict(saved, issues=issues, excluded=None)], viewpoints(book, self.cid))
                self.assertIsInstance(view.get("evidence_issues"), list)
                self.assertEqual([reason] if reason else [], [p["reason"] for p in view["evidence_issues"]])
                self.assertEqual("unavailable" if reason else "available", view["evidence_status"])
                self.assertIs(view["needs_review"], bool(reason))
        self.assertEqual(changes, self.conn.total_changes)
        self.assertEqual([saved], Book(self.conn, at(13)).rows("thesis", history=True))

    @unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra")
    def test_new_evidence_revision_never_replaces_the_cited_version(self):
        revised = self.evidence(b"revised", 11, evidence_id=self.proof["object_id"])
        self.verify(revised, 12, "conflict")
        self.verify(revised, 13, "verified")
        client = self.client()
        self.assertNotIn("已修订", self.section(client, 10))
        for hour, outcome in [(11, "未核验"), (12, "证据冲突"), (13, "已核验")]:
            with self.subTest(hour=hour):
                section = self.section(client, hour)
                self.assertIn("关键证据已修订", section)
                self.assertIn("引用 v1 已核验", section)
                self.assertIn("最新 v2 " + outcome, section)
                self.assertIn("待人工复核", section)
                self.assertNotIn("引用证据有效", section)
                (view,) = company(Book(self.conn, at(hour)), self.sid)["theses"]
                self.assertEqual(self.proof, view["data"]["proofs"][0]["subject_ref"])

    @unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra")
    def test_only_latest_visible_version_of_each_thesis_can_need_review(self):
        self.verify(self.proof, 11, "revoked")
        other = self.evidence(b"independent source", 12)
        revision = self.proposal(
            other, 12, headline="Revised growth", thesis_id=self.thesis["object_id"], base_version=1
        )
        revised = self.save("thesis-import", 12, revision)
        parallel = self.evidence(b"parallel source", 13)
        second = self.save("thesis-import", 13, self.proposal(parallel, 13, headline="Parallel thesis"))
        self.verify(parallel, 14, "conflict")
        client = self.client()
        views = client.get(self.api).json()["theses"]
        self.assertEqual([revised, second], [r["ref"] for r in views])
        self.assertEqual([False, True], [r.get("needs_review") for r in views])
        latest = self.section(client)
        self.assertEqual(1, latest.count("待人工复核"))
        parallel_text, rest = latest.split("Revised growth")
        revised_text, historical = rest.split("Synthetic growth")
        self.assertIn("证据冲突", parallel_text)
        self.assertIn("待人工复核", parallel_text)
        self.assertIn("引用证据有效", revised_text)
        self.assertIn("历史版本", historical)
        self.assertIn("关键证据已撤销", historical)
        self.assertIn("原判断：有证据支持", historical)
        past = self.section(client, 11)
        self.assertIn("待人工复核", past)
        self.assertNotIn("历史版本", past)
        self.assertNotIn("Revised growth", past)
        self.assertNotIn("Parallel thesis", past)

    @unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra")
    def test_independent_review_reasons_and_closed_thesis(self):
        other = self.evidence(b"counterexample", 11)
        sources = [dict(id=other["object_id"], key="sales", stance="challenge")]
        challenged = self.proposal(
            other,
            11,
            headline="Counterexample",
            status="challenged",
            sources=sources,
            review_due="2025-01-04",
        )
        self.save("thesis-import", 11, challenged)
        self.save("thesis-import", 12, self.proposal(other, 12, status="closed", headline="Closed"))
        self.save(
            "thesis-import", 13, self.proposal(other, 13, status="draft", sources=[], headline="Draft")
        )
        self.verify(self.proof, 14, "revoked")
        self.verify(other, 15, "rejected")
        client = self.client()
        self.assertIn("重大反例", self.section(client, 11))
        self.assertNotIn("已过复核日", self.section(client, 11))
        latest = self.section(client)
        self.assertIn("已过复核日", latest)
        self.assertIn("未关联证据", latest)
        self.assertIn("关键证据已拒绝", latest)
        self.assertEqual(2, latest.count("待人工复核"))

    @unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra")
    def test_missing_original_is_not_reported_as_verified(self):
        sha = Book(self.conn, at(10)).exact(self.proof)["data"]["original_sha256"]
        (archive(self.conn) / sha).unlink()
        section = self.section(self.client())
        self.assertIn("原件缺失或损坏", section)
        self.assertIn("待人工复核", section)
        self.assertNotIn(str(self.root), section)

    @unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra")
    def test_restricted_instances_cannot_read_thesis_or_reason(self):
        self.verify(self.proof, 11, "revoked")
        for config in [dict(allow_remote=True), dict(demo=True)]:
            client = self.client(**config)
            for path in (self.page, self.api):
                response = client.get(path, params={"as_of": at(11).isoformat()})
                self.assertEqual(404, response.status_code)
                self.assertNotIn("Synthetic growth", response.text)
                self.assertNotIn(self.proof["object_id"], response.text)
