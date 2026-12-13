"""Offline transfer is an explicit, account-scoped, read-only operation."""

import json
import stat

from scripts.cockpit_demo import cli
from tests.test_valuation_dependencies import ResearchCase


class MobileExport(ResearchCase):
    def export(self, name, *options, account="fixture"):
        output = self.path.parent / name
        result = cli(
            "mobile-export",
            "--db",
            self.root / "account.sqlite3",
            "--research-db",
            self.path,
            "--account",
            account,
            "--output",
            output,
            *options,
        )
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        self.assertEqual(result["bytes"], output.stat().st_size)
        return json.loads(output.read_text())

    def test_minimal_projection_all_rows_and_no_mutation(self):
        before = list(self.c.iterdump())
        d = self.export("first.mobile.json", "--schema-version", "1")
        self.assertEqual(1, d["schemaVersion"])
        self.assertEqual("partial", d["state"])
        self.assertEqual(3, d["coverage"]["known"])
        self.assertEqual(2, d["coverage"]["revalue"])
        self.assertEqual(1, len(d["priorities"]))
        self.assertEqual(["000001", "00001.HK", "999999"], [p["symbol"] for p in d["positions"]])
        self.assertIsNone(d["positions"][-1]["name"])
        self.assertFalse(d["includesBalances"])
        self.assertTrue(all(p["quantity"] is None and p["weight"] is None for p in d["positions"]))
        self.assertEqual(1, len(d["history"]))
        self.assertNotIn("fixture", json.dumps(d))
        for key in (
            "store_id",
            "snapshot_data",
            "original_sha256",
            "ledger_store",
            "account_id",
            "proofs",
            "review_note",
            "actor",
            "content_hash",
            "execution_authorized",
        ):
            self.assertNotIn('"' + key + '"', json.dumps(d))
        self.assertEqual(before, list(self.c.iterdump()))
        with self.assertRaises(ValueError):
            self.export("first.mobile.json", "--schema-version", "1")

    def test_cutoff_and_frozen_decision_do_not_change(self):
        old = self.export("before.mobile.json", "--as-of", self.summary["before"])
        latest = self.export("now.mobile.json", "--include-balances")
        self.assertEqual(2, old["coverage"]["l2"])
        self.assertEqual([], old["history"])
        self.assertEqual(0, latest["coverage"]["l2"])
        a, h, _ = latest["positions"]
        self.assertEqual("20", a["quantity"])
        self.assertIsNone(a["weight"])
        self.assertIsNone(latest["nav"])
        self.assertEqual(["CNY", "HKD"], [a["currency"], h["currency"]])
        self.assertEqual("challenged", a["theses"][0]["status"])
        self.assertEqual("supported", latest["history"][0]["positions"][0]["thesisStatus"])
        changes = {c["kind"]: c for c in latest["priorities"][0]["changes"]}
        self.assertEqual("supported", changes["thesis"]["before"])
        self.assertEqual("challenged", changes["thesis"]["after"])
        self.assertEqual("usable", changes["l2"]["before"])
        self.assertEqual("review", changes["l2"]["after"])
        self.assertCountEqual(["000001", "00001.HK"], changes["l2"]["symbols"])
        self.assertEqual("10", a["scenarios"][1]["price"]["value"])
        self.assertFalse(a["scenarios"][1]["price"]["usable"])
        self.assertTrue(old["positions"][0]["scenarios"][1]["price"]["usable"])

    def test_unknown_and_cross_account_isolation(self):
        d = self.export("empty.mobile.json", account="empty")
        self.assertEqual("unknown", d["state"])
        self.assertIsNone(d["coverage"]["known"])
        self.assertFalse(d["positions"] or d["history"] or d["priorities"])
        with self.assertRaises(ValueError):
            self.export("bad.mobile.json", account="absent")
        self.assertFalse((self.path.parent / "bad.mobile.json").exists())
        with self.assertRaises(ValueError):
            self.export("future.mobile.json", "--as-of", "2099-01-01T00:00:00Z")

    def test_watchlist_uses_explicit_verified_listing_and_never_changes_holdings(self):
        sid = self.a["security_id"]
        data = self.export(
            "watch.mobile.json", "--track-security", sid, "--track-security", sid, account="empty"
        )
        self.assertEqual("unknown", data["state"])
        self.assertEqual([], data["positions"])
        self.assertIsNone(data["coverage"]["known"])
        self.assertEqual([], data["priorities"])
        self.assertEqual(1, len(data["watchlist"]))
        listing = data["watchlist"][0]
        self.assertTrue(listing["companyId"])
        self.assertIsNone(listing["quantity"])
        held = self.export("also-held.mobile.json", "--track-security", sid)
        self.assertFalse(held["watchlist"])
        self.assertEqual(listing["companyId"], held["positions"][0]["companyId"])
        with self.assertRaises(ValueError):
            self.export("invalid.mobile.json", "--track-security", "unverified")
        self.assertFalse((self.path.parent / "invalid.mobile.json").exists())

    def test_explanations_quotes_and_sources_use_the_right_cutoff_and_listing(self):
        old = self.export("old.mobile.json", "--as-of", self.summary["before"])
        current = self.export("changed.mobile.json")
        a, h, unknown = current["positions"]
        self.assertEqual(2, current["schemaVersion"])
        self.assertNotEqual(old["snapshotId"], current["snapshotId"])
        self.assertEqual(old["accountScope"], current["accountScope"])
        self.assertLess(old["asOf"], old["generatedAt"])
        self.assertEqual(current["priorities"][0]["companyId"], a["companyId"])
        self.assertEqual(a["companyId"], h["companyId"])
        self.assertNotEqual(a["securityId"], h["securityId"])
        self.assertNotEqual(a["scenarioContext"]["run"], h["scenarioContext"]["run"])
        self.assertEqual(a["scenarioContext"]["primary"], h["scenarioContext"]["primary"])
        self.assertEqual("2024-12-31", a["metricsContext"]["periodEnd"])
        self.assertEqual("Synthetic growth", current["history"][0]["positions"][0]["thesisTitle"])
        self.assertEqual(1, current["history"][0]["positions"][0]["primary"]["version"])
        self.assertIsNone(current["watchlist"])
        self.assertIsNone(unknown["companyId"])
        self.assertEqual(["20", "11"], [p["scenarioContext"]["quote"]["price"] for p in (a, h)])
        self.assertNotEqual(a["scenarioContext"]["quote"]["at"], h["scenarioContext"]["quote"]["at"])
        self.assertEqual("support", old["positions"][0]["theses"][0]["sources"][0]["stance"])
        self.assertNotIn("volume fell", json.dumps(old))
        for row in (a, h):
            thesis = row["theses"][0]
            self.assertTrue(thesis["reason"])
            self.assertEqual("volume fell", thesis["feedback"])
            self.assertEqual("volume grows", thesis["original"]["claims"][0])
            self.assertEqual(1, thesis["boundVersion"])
            self.assertEqual(2, thesis["version"])
            source = thesis["sources"][0]
            self.assertEqual("synthetic", source["source"])
            self.assertEqual("table 1", source["locator"])
            self.assertEqual("challenge", source["stance"])
            self.assertTrue(source["available"])
            self.assertEqual([], thesis["observations"])

    def test_observation_comes_from_verified_financial_facts(self):
        from scripts.cockpit_demo import now

        p = self.fixture(16)
        p["hypotheses"] = [
            dict(
                key="volume",
                claim="保持毛利率",
                falsifier="下降需复核",
                materiality="high",
                metric_id="gross_margin",
                threshold="0.41",
                operator="lt",
                threshold_unit="ratio",
                scope="consolidated",
                period_type="annual",
                comparison_basis="reported_level",
                confirmation_count=2,
                review_cadence="quarterly",
                expected_low="0.41",
                expected_high="0.5",
            )
        ]
        self.save("thesis-import", dict(p, headline="合成观察", formed_at=now()))
        data = self.export("observed.mobile.json")
        thesis = next(t for t in data["positions"][0]["theses"] if t["title"] == "合成观察")
        (observation,) = thesis["observations"]
        self.assertEqual("0.4", observation["value"])
        self.assertEqual("below", observation["comparison"])
        self.assertEqual("2024-12-31", observation["period"])
        self.assertEqual("p1", observation["sources"][0]["locator"])
