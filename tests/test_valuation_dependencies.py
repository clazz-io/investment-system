"""Synthetic formal runs. A/H have 100 shares each, profit 200 and EPS 1."""

import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from investment_ledger.app.commands.cockpit import command
from investment_ledger.app.queries.cockpit import opportunities, valuation_rows
from investment_ledger.db import connect
from investment_ledger.research_recovery import bundle, restore, validate
from investment_ledger.research_store import Book
from scripts.backup_db import backup
from scripts.cockpit_demo import cli, now, run


class ResearchCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.cockpit_clock import after_close

        after_close(cls)
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name) / "fixture"
        cls.summary = run(cls.root)
        cls.bundle = cls.root / "bundle"
        bundle(cls.root / "research.sqlite3", cls.bundle, backup)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.db"
        restore(self.bundle, self.path, backup)
        self.c = connect(self.path)
        self.addCleanup(self.c.close)
        self.a, self.h = self.fixture(10), self.fixture(12)

    def fixture(self, n):
        return json.loads(next(self.root.glob(f"{n:02}-*.json")).read_text())

    def save(self, cmd, p):
        preview = command(self.c, cmd, p)
        return command(self.c, cmd, p, confirm=preview["confirmation_digest"], key=uuid4().hex)["ref"]

    def verify(self, ref, outcome="verified"):
        self.save(
            "verify",
            dict(
                kind=ref["object_type"],
                id=ref["object_id"],
                version=ref["version"],
                outcome=outcome,
                reason="synthetic",
            ),
        )

    def market(self, p, *, revision=False, verified=True):
        if revision:
            p = dict(p, market_id=self.market_ref(p)["object_id"])
        ref = self.save("market-import", p)
        if verified:
            self.verify(ref)
        return ref

    def market_ref(self, p):
        return next(
            r["ref"]
            for r in Book(self.c, now()).rows("market", self.summary["company"])
            if r["data"]["security_id"] == p["security_id"]
        )

    def preview(self, idx=14, **overrides):
        p = dict(self.fixture(idx), as_of=now())
        p.update(overrides)
        return command(self.c, "valuation-run", p)["computed_result"]

    def row(self, at=None, index=0):
        return valuation_rows(Book(self.c, at or now()))[index]


class Dependencies(ResearchCase):
    def test_other_class_update_and_recorded_state(self):
        frozen = self.row()
        at = now()
        newer = (datetime.fromisoformat(self.h["quote_at"]) + timedelta(microseconds=1)).isoformat()
        self.market(dict(self.h, quote_at=newer, coverage_until=newer, known_at=now(), price="22"))
        row = self.row()
        self.assertEqual("15", row["data"]["result"]["metrics"]["issuer_blended_pe"])
        self.assertFalse(row["usable"], row["limitations"])
        self.assertTrue(row["valuation_review_required"])
        self.assertEqual(frozen, self.row(at))
        self.assertEqual(frozen["data"], row["data"])
        self.assertEqual(frozen["ref"], row["ref"])
        self.assertTrue(row["metric_status"]["security_pe_basic"]["usable"])
        self.assertFalse(row["metric_status"]["issuer_blended_pe"]["usable"])
        self.assertEqual("20", self.preview(15, valuation_at=newer)["metrics"]["security_pe_basic"])
        self.market(dict(self.a, coverage_until=newer, known_at=now()), revision=True)
        self.assertEqual("20", self.preview(valuation_at=newer)["metrics"]["issuer_blended_pe"])
        self.assertEqual(4, validate(self.c)["runs"])

    def test_conflicting_close_blocks_old_and_new_pe(self):
        self.market(dict(self.a, price="40"))
        result = self.preview()
        self.assertIn("conflicting close", result["market_gaps"].values())
        self.assertFalse(self.row()["usable"], self.row()["limitations"])
        self.assertTrue(self.row()["metric_status"]["gross_margin"]["usable"])
        self.assertFalse(self.row()["metric_status"]["security_pe_basic"]["usable"])
        self.assertEqual(4, validate(self.c)["runs"])

    def test_own_later_unverified_close_then_approval(self):
        at = (datetime.fromisoformat(self.a["quote_at"]) + timedelta(minutes=1)).isoformat()
        ref = self.market(dict(self.a, quote_at=at, price="30"), verified=False)
        self.assertFalse(self.row()["usable"])
        self.assertIsNone(self.preview()["metrics"]["security_pe_basic"])
        self.verify(ref)
        self.assertFalse(self.row()["usable"])
        self.assertEqual("30", self.preview()["metrics"]["security_pe_basic"])
        self.assertEqual("20", self.preview()["metrics"]["issuer_blended_pe"])

    def test_missing_other_class_count_preserves_security_pe(self):
        self.market(dict(self.a, class_shares={self.a["security_id"]: "100"}), revision=True)
        r = self.preview()
        self.assertEqual("20", r["metrics"]["security_pe_basic"])
        self.assertIsNone(r["metrics"]["issuer_blended_pe"])
        self.assertIsNone(r["metrics"]["issuer_market_cap"])
        self.assertIn("shares", r["missing"]["issuer_blended_pe"])

    def test_fx_revision_and_revocation_are_local(self):
        ref = self.market(dict(self.h, fx=dict(self.h["fx"], rate="2.2")), revision=True)
        self.assertEqual("12.5", self.preview()["metrics"]["issuer_blended_pe"])
        for outcome in ("verified", "revoked"):
            with self.subTest(outcome=outcome):
                if outcome == "revoked":
                    self.verify(ref, outcome)
                    self.assertIsNone(self.preview()["metrics"]["issuer_blended_pe"])
                r = self.row()
                self.assertFalse(r["usable"])
                self.assertTrue(r["metric_status"]["security_pe_basic"]["usable"])
                self.assertFalse(r["metric_status"]["issuer_blended_pe"]["usable"])
                cards = opportunities(Book(self.c, now()), unique=True)["cards"]
                self.assertEqual(
                    "20", next(c["pe"] for c in cards if c["security_id"] == self.a["security_id"])
                )

    def test_weighted_current_and_conflicting_counts(self):
        counts = dict(self.a["class_shares"])
        counts[self.h["security_id"]] = "200"
        self.market(dict(self.h, class_shares=counts), revision=True)
        self.assertEqual("20", self.preview()["metrics"]["security_pe_basic"])
        self.assertIsNone(self.preview()["metrics"]["issuer_blended_pe"])
        self.assertFalse(self.row()["usable"])
        self.market(dict(self.a, class_shares=counts), revision=True)
        self.assertEqual("20", self.preview()["metrics"]["issuer_blended_pe"])
        self.assertEqual("20", self.preview()["metrics"]["security_pe_basic"])

    def test_changed_rights_are_not_equal_eps(self):
        p = self.fixture(3)
        p["mappings"] = [dict(p["mappings"][1], economic_rights="preferred")]
        self.save("identity-review", p)
        self.assertIsNone(self.preview()["metrics"]["security_pe_basic"])
        self.assertFalse(self.row()["usable"])
        self.assertTrue(self.row()["metric_status"]["cash_after_capex"]["usable"])

    def test_verified_current_share_correction_preserves_period_eps(self):
        shares = dict(self.a["class_shares"])
        shares[self.a["security_id"]] = "150"
        ref = self.market(dict(self.a, class_shares=shares), revision=True, verified=False)
        self.assertFalse(self.row()["metric_status"]["security_pe_basic"]["usable"])
        self.verify(ref)
        states = self.row()["metric_status"]
        self.assertTrue(states["security_pe_basic"]["usable"])
        self.assertFalse(states["issuer_blended_pe"]["usable"])
        self.assertFalse(states["issuer_market_cap"]["usable"])

    def test_fact_changes_only_affect_dependent_metrics(self):
        p = dict(self.fixture(8), facts_id=self.summary["facts_id"])
        p["values"]["ordinary_profit"] = "100"
        ref = self.save("facts-import", p)
        for decision in (None, "verified", "revoked"):
            if decision:
                self.verify(ref, decision)
            with self.subTest(outcome=decision):
                old = self.row()
                self.assertFalse(old["usable"])
                self.assertTrue(old["metric_status"]["gross_margin"]["usable"])
                self.assertEqual(
                    "40" if decision == "verified" else None, self.preview()["metrics"]["security_pe_basic"]
                )
        self.assertEqual(4, validate(self.c)["runs"])

    def test_unrelated_company_quote_is_ignored(self):
        pool = self.path.with_suffix(".json")
        pool.write_text(
            json.dumps(
                dict(
                    pool="other",
                    version=1,
                    source="synthetic",
                    members=[
                        dict(
                            exchange="SZSE", code="2", group="core", stage="research", name="Other", rank=1
                        )
                    ],
                )
            )
        )
        args = ("pool-import", "--db", self.path, "--input", pool)
        cli(*args, "--confirm", cli(*args)["receipt"])
        other = next(c for c in cli("opportunity-list", "--db", self.path)["cards"] if c["pool"] == "other")
        s = cli("company-profile", "--db", self.path, "--security", other["security_id"])["security"]
        mapping = dict(
            self.fixture(3)["mappings"][0],
            mapping_id=s["mapping_ref"]["object_id"],
            security_id=other["security_id"],
            code="2",
        )
        self.save(
            "identity-review", dict(self.fixture(3), company_id=other["company_id"], mappings=[mapping])
        )
        self.market(
            dict(self.a, security_id=other["security_id"], class_shares={other["security_id"]: "100"})
        )
        self.assertTrue(self.row()["usable"])

    def test_expiry_preserves_non_market_metrics(self):
        book = Book(self.c, datetime.fromisoformat(now()) + timedelta(days=8))
        r = valuation_rows(book)[0]
        self.assertFalse(r["usable"])
        self.assertTrue(r["metric_status"]["fcfe"]["usable"])
        self.assertFalse(r["metric_status"]["issuer_blended_pe"]["usable"])

    def test_only_verified_weighted_count_needed_for_basic_eps(self):
        self.market(dict(self.a, class_shares={}), revision=True)
        request = dict(self.fixture(14), as_of=now())
        result = command(self.c, "valuation-run", request)
        self.assertEqual("20", result["computed_result"]["metrics"]["security_pe_basic"])
        self.assertIsNone(result["computed_result"]["metrics"]["issuer_blended_pe"])
        ref = self.save("valuation-run", request)
        row = self.row(index=-1)
        self.assertEqual(row["ref"], ref)
        self.assertTrue(row["usable"])
        status = row["metric_status"]["security_pe_basic"]
        self.assertTrue(status["usable"])
        self.assertIn("weighted_basic_shares", status["fields"])
        self.assertEqual(
            {
                "facts",
                "market",
                "evidence",
                "verification",
                "security_mapping",
                "company",
                "model",
                "metric_definition",
            },
            {d["object_type"] for d in status["dependencies"]},
        )
        self.assertEqual(5, validate(self.c)["runs"])

    def test_missing_weighted_shares_does_not_remove_group_or_fcfe_yield(self):
        p = dict(self.fixture(8), facts_id=self.summary["facts_id"])
        del p["values"]["weighted_basic_shares"]
        self.verify(self.save("facts-import", p))
        r = self.preview()
        self.assertIsNone(r["metrics"]["security_pe_basic"])
        self.assertIn("weighted_basic_shares", r["missing"]["security_pe_basic"])
        self.assertEqual("15", r["metrics"]["issuer_blended_pe"])
        self.assertEqual("3000", r["metrics"]["issuer_market_cap"])
        self.assertTrue(r["metrics"]["fcfe_yield"].startswith("0.0233333333333"))

    def test_missing_profit_or_unverified_independent_column_is_local(self):
        f = dict(self.fixture(8), values={"ordinary_profit": "300"})
        self.save("facts-import", f)
        r = self.preview()
        self.assertIsNone(r["metrics"]["security_pe_basic"])
        self.assertIn("unverified", r["missing"]["security_pe_basic"])
        self.assertEqual("3000", r["metrics"]["issuer_market_cap"])
        r = self.row()
        self.assertTrue(r["metric_status"]["issuer_market_cap"]["usable"])
        self.assertFalse(r["metric_status"]["issuer_blended_pe"]["usable"])
        self.assertTrue(r["metric_status"]["fcfe"]["usable"])

    def test_thesis_feedback_blocks_only_dependent_scenarios(self):
        old = self.row(self.summary["before"], 2)
        self.assertTrue(old["metric_status"]["cases.base.fair_price"]["usable"])
        self.assertEqual("10", old["metric_status"]["cases.base.fair_price"]["value"])
        self.assertEqual("3000", old["metric_status"]["market_ev"]["value"])
        live = self.row(index=2)
        self.assertTrue(live["metric_status"]["security_pe_basic"]["usable"])
        self.assertFalse(live["metric_status"]["cases.base.margin"]["usable"])
        self.assertIn("thesis_review_required", live["metric_status"]["cases.base.margin"]["limitations"])
        self.assertFalse(live["metric_status"]["security_pe_diluted"]["usable"])
        self.assertFalse(live["metric_status"]["ev_ebitda"]["usable"])

    def test_new_full_share_class_affects_group_even_without_quote(self):
        p = self.fixture(3)
        change = dict(p["mappings"][0], code="000003")
        del change["security_id"], change["mapping_id"]
        self.save("identity-review", dict(p, mappings=[change]))
        self.assertFalse(self.row()["usable"])
        self.assertIsNone(self.preview()["metrics"]["issuer_blended_pe"])
        self.assertEqual("20", self.preview()["metrics"]["security_pe_basic"])

    def test_missing_peer_fx_isolated_from_cny_pe(self):
        q = dict(self.h)
        del q["fx"]
        self.market(q, revision=True)
        r = self.preview()
        self.assertEqual("20", r["metrics"]["security_pe_basic"])
        self.assertIsNone(r["metrics"]["issuer_blended_pe"])
        self.assertIn("FX", r["missing"]["issuer_blended_pe"])
        self.assertIsNone(self.preview(15)["metrics"]["security_pe_basic"])

    def test_unverified_incompatible_profit_does_not_mask_valid_cash(self):
        f = dict(self.fixture(8), values={"ordinary_profit": "300"}, revision_basis="restated")
        self.save("facts-import", f)
        current = self.preview()
        self.assertEqual("50", current["metrics"]["cash_after_capex"])
        self.assertIsNone(current["metrics"]["security_pe_basic"])
        self.assertIn("unverified", current["missing"]["security_pe_basic"])

    def reassess(self):
        item = self.fixture(22)
        book = Book(self.c, now())
        base = book.get("thesis", item["revision"]["thesis_id"])["ref"]
        prev = book.get("feedback", item["item_id"])["ref"]
        revision = dict(
            item["revision"],
            base_version=2,
            status="supported",
            formed_at=now(),
            sources=[dict(item["revision"]["sources"][0], stance="support")],
        )
        self.save(
            "feedback",
            dict(
                item,
                revision=revision,
                previous_decision=prev,
                rebase_ref=base,
                rebase_reason="current basis",
                outcome="correction",
                note="reassessed",
            ),
        )
        p = self.fixture(17)
        p["primary_thesis_ref"] = Book(self.c, now()).get("thesis", base["object_id"])["ref"]
        p["assumptions"]["formed_at"] = now()
        self.save("valuation-run", dict(p, as_of=now()))

    def test_new_peer_counts_block_allocation_but_not_operating_ev(self):
        self.reassess()
        self.market(dict(self.h, price="22"), revision=True)
        peer = self.row(index=-1)["metric_status"]
        self.assertTrue(peer["cases.base.fair_price"]["usable"])
        self.assertFalse(peer["issuer_market_cap"]["usable"])
        shares = self.h["class_shares"].copy()
        shares[self.h["security_id"]] = "200"
        self.market(dict(self.h, class_shares=shares), revision=True)
        peer = self.row(index=-1)["metric_status"]
        self.assertFalse(peer["cases.base.fair_price"]["usable"])
        self.assertTrue(peer["cases.base.operating_ev"]["usable"])
        self.assertTrue(peer["security_pe_basic"]["usable"])

    def test_existing_peer_later_close_cannot_hide_measurement_day_conflict(self):
        self.reassess()
        counts = {k: v + ".00" for k, v in self.h["class_shares"].items()}
        self.market(dict(self.h, class_shares=counts), revision=True)
        self.assertTrue(self.row(index=-1)["metric_status"]["cases.base.fair_price"]["usable"])
        counts[self.h["security_id"]] = "200"
        self.market(dict(self.h, class_shares=counts), revision=True)
        newer = (datetime.fromisoformat(self.h["quote_at"]) + timedelta(seconds=1)).isoformat()
        self.market(dict(self.h, quote_at=newer, coverage_until=newer, known_at=now()))
        self.assertIn("conflicting class shares", self.preview()["market_gaps"].values())
        states = self.row(index=-1)["metric_status"]
        self.assertFalse(states["cases.base.fair_price"]["usable"])
        self.assertTrue(states["cases.base.operating_ev"]["usable"])

    def test_newly_eligible_peer_shares(self):
        from investment_ledger.app.errors import AppError

        peer = dict(self.h)
        peer.pop("fx")
        self.market(peer, revision=True)
        self.reassess()
        old = self.row(index=-1)
        self.assertEqual("L2", old["data"]["analysis_level"])
        self.assertIn("missing suitable FX", old["data"]["result"]["market_gaps"].values())
        self.assertEqual("10", old["metric_status"]["cases.base.fair_price"]["value"])
        self.assertTrue(old["usable"])
        cutoff = now()
        shares = dict(self.h["class_shares"])
        shares[self.h["security_id"]] = "200"
        self.market(dict(self.h, class_shares=shares), revision=True)
        current = self.row(index=-1)
        self.assertEqual(old, self.row(at=cutoff, index=-1))
        self.assertEqual(old["data"], current["data"])
        self.assertEqual(5, validate(self.c)["runs"])
        self.assertIn("conflicting class shares", self.preview()["market_gaps"].values())
        p = dict(current["data"]["request"], assumptions=current["assumptions"], as_of=now())
        try:
            preview = command(self.c, "valuation-run", p)
        except AppError as exc:
            self.assertIn("incomplete_market_context", str(exc))
        else:
            self.assertFalse(preview["metric_status"]["cases.base.fair_price"]["usable"])
        status = current["metric_status"]
        self.assertTrue(status["security_pe_basic"]["usable"])
        self.assertTrue(status["cases.base.operating_ev"]["usable"])
        self.assertEqual(
            [False, False, False],
            [current["usable"], status["cases.base.fair_price"]["usable"],
             status["cases.base.margin"]["usable"]],
            "New verified conflicting shares must invalidate the saved allocation",
        )

        # A second later close with matching counts cannot erase the conflict
        # at the original measurement time.
        newer = (datetime.fromisoformat(self.h["quote_at"]) + timedelta(seconds=1)).isoformat()
        self.market(dict(self.h, quote_at=newer, coverage_until=newer, known_at=now()))
        self.assertIn("conflicting class shares", self.preview()["market_gaps"].values())
        self.assertFalse(self.row(index=-1)["metric_status"]["cases.base.fair_price"]["usable"])

    def test_model_revision_and_original_seals(self):
        before = self.row()
        book = Book(self.c, now())
        old = book.get("model", "fcff-rolling")
        with self.c:
            book.add("model", dict(old["data"], version=2), "fcff-rolling")
        self.assertFalse(self.row()["usable"])
        self.assertEqual(before["data"], self.row()["data"])
        self.assertEqual(4, validate(self.c)["runs"])

    def test_new_verified_conflicting_basis_does_not_discard_other_fields(self):
        source = dict(self.fixture(8), values={"ordinary_profit": "250"}, revision_basis="restated")
        self.verify(self.save("facts-import", source))
        result = self.preview()
        self.assertEqual("50", result["metrics"]["cash_after_capex"])
        self.assertIsNone(result["metrics"]["issuer_blended_pe"])
        self.assertIn("incomparable", result["missing"]["security_pe_basic"])

    def test_changed_price_alone_does_not_rewrite_per_share_value(self):
        # Build a second supported version, correcting the earlier synthetic challenge.
        self.reassess()
        self.market(dict(self.a, price="30"), revision=True)
        states = self.row(index=-1)["metric_status"]
        self.assertFalse(states["cases.base.margin"]["usable"])
        self.assertTrue(states["cases.base.fair_price"]["usable"])
        self.assertEqual("10", states["cases.base.fair_price"]["value"])
        self.assertFalse(states["security_pe_basic"]["usable"])

    def test_market_cap_alone_needs_no_eps_but_zero_profit_stays_unknown(self):
        p = dict(self.fixture(8), facts_id=self.summary["facts_id"])
        p["values"]["ordinary_profit"] = "0"
        self.verify(self.save("facts-import", p))
        current = self.preview()
        self.assertIsNone(current["metrics"]["security_pe_basic"])
        self.assertIn("nonpositive", current["missing"]["issuer_blended_pe"])
        self.assertEqual("3000", current["metrics"]["issuer_market_cap"])

    def test_legacy_run_replay_with_pre_fix_missing_counts(self):
        from investment_ledger.research_recovery import replay
        from investment_ledger.research_store import digest

        self.market(dict(self.a, class_shares={self.a["security_id"]: "100"}), revision=True)
        v = command(self.c, "valuation-run", dict(self.fixture(14), as_of=now()))
        m = v["input_manifest"]
        m.pop("dependency_policy")
        snapshots = {}
        with self.c:
            b = Book(self.c, now())
            for key, item in v["candidate_snapshots"].items():
                body = item["content"]
                if key == "market":
                    body.pop("listings")
                snapshots[key] = b.add(key, body, digest(body))
        # v1 incorrectly cleared both PEs. Replay must preserve even that historical gap.
        result = dict(
            financial_currency="CNY",
            period_type="annual",
            metrics=dict(
                security_pe_basic=None,
                issuer_blended_pe=None,
                cash_after_capex="50",
                gross_margin="0.4",
                fcfe="70",
            ),
            missing=dict.fromkeys(
                ["security_pe_basic", "issuer_blended_pe"], "missing or incomparable inputs"
            ),
            market_gaps={self.a["security_id"]: "unknown rights or missing class shares"},
        )
        row = dict(
            data=dict(
                m,
                manifest=m,
                snapshots=snapshots,
                input_hash=digest([m, snapshots]),
                result=result,
                result_hash=digest(result),
                request=dict(self.fixture(14), as_of=m["as_of"]),
            )
        )
        replay(b, row)
        self.assertEqual("20", self.preview()["metrics"]["security_pe_basic"])
        row["data"]["result"]["metrics"]["security_pe_basic"] = "20"
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            replay(b, row)

    def test_peer_added_with_same_counts_and_later_pending_conflict(self):
        peer = dict(self.h)
        peer.pop("fx")
        self.market(peer, revision=True)
        self.reassess()
        original = self.row(index=-1)
        self.market(self.h, revision=True)
        self.assertTrue(self.row(index=-1)["metric_status"]["cases.base.fair_price"]["usable"])
        cutoff = now()
        counts = {**self.h["class_shares"], self.h["security_id"]: "200"}
        ref = self.market(dict(self.h, class_shares=counts), revision=True, verified=False)
        for step in (None, "verified", "revoked"):
            if step:
                self.verify(ref, step)
            state = self.row(index=-1)["metric_status"]
            self.assertFalse(state["cases.base.fair_price"]["usable"])
            self.assertTrue(state["cases.base.operating_ev"]["usable"])
            self.assertTrue(state["security_pe_basic"]["usable"])
        self.assertEqual(original["data"], self.row(at=cutoff, index=-1)["data"])
        self.assertTrue(self.row(at=cutoff, index=-1)["usable"])
