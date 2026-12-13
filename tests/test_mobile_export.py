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
        d = self.export("first.mobile.json")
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
            self.export("first.mobile.json")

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
