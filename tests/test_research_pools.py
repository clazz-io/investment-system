import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class PoolEntryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "ledger.sqlite"
        self.path = self.db.with_suffix(".json")
        self.cli("init")
        self.doc = {
            "pool": "synthetic electronics",
            "version": 1,
            "source": "fixture A",
            "members": [self.card(i, "SZSE") for i in range(1, 16)],
        }

    @staticmethod
    def card(i, exchange):
        return {
            "exchange": exchange,
            "code": str(i),
            "name": f"fixture {i}",
            "group": "core" if i % 2 else "reserve",
            "stage": "draft",
        }

    def cli(self, *args, ok=True):
        result = subprocess.run(
            [sys.executable, "-m", "investment_ledger", *args, "--db", str(self.db)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode == 0, ok, result.stderr + result.stdout)
        return result.stdout

    def load(self, *args, ok=True):
        self.path.write_text(json.dumps(self.doc))
        return json.loads(self.cli("research", "pool-import", "--input", str(self.path), *args, ok=ok))

    def test_preview_confirmation_history_and_isolation(self):
        self.doc["members"].append(dict(self.doc["members"][0], code="000001"))
        receipt = self.load()["receipt"]
        self.assertEqual([], json.loads(self.cli("research", "pool-queue")))
        self.load("--confirm", "wrong", ok=False)
        self.assertEqual("imported", self.load("--confirm", receipt)["status"])
        self.assertEqual("already_imported", self.load("--confirm", receipt)["status"])
        old = json.loads(self.cli("research", "pool-queue"))
        self.assertEqual(15, len(old))
        self.doc["members"][0].update(stage="review", thesis="fixture thesis", falsifier="fixture threshold")
        self.doc["members"].pop()
        self.load(ok=False)
        self.doc["version"] = 2
        self.load("--confirm", self.load()["receipt"])
        self.doc.update(pool="synthetic HK consumer", source="fixture H", members=[self.card(1, "HKEX")])
        self.load("--confirm", self.load()["receipt"])
        cards = json.loads(self.cli("research", "pool-queue"))
        self.assertEqual(16, len(cards))
        self.assertEqual(
            {("HKEX", "00001"), ("SZSE", "000001")},
            {(c["exchange"], c["code"]) for c in cards if c["name"] == "fixture 1"},
        )
        self.assertEqual(
            old, json.loads(self.cli("research", "pool-queue", "--as-of", old[0]["recorded_at"]))
        )
        with sqlite3.connect(self.db) as conn:
            for table in ("instruments", "universe_members", "decision_snapshots", "trades", "replay_events"):
                self.assertEqual(0, conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])

    def test_ranked_queue(self):
        self.doc["members"][0].update(rank=2, priority_tier="A", group="watch")
        self.doc["members"][14].update(rank=1, priority_tier="S")
        self.load("--confirm", self.load()["receipt"])
        cards = json.loads(self.cli("research", "pool-queue"))
        self.assertEqual(
            [(1, "S", "000015"), (2, "A", "000001")],
            [(c["rank"], c["priority_tier"], c["code"]) for c in cards[:2]],
        )
        self.doc["members"][0]["rank"] = 1
        self.load(ok=False)

    def test_invalid_cards(self):
        for update in (
            {"exchange": "A"},
            {"code": 1},
            {"code": "1234567"},
            {"code": None},
            {"stage": "review"},
            {"group": "active"},
            {"rank": True},
            {"rank": 0},
            {"priority_tier": "S"},
            {"rank": 1, "priority_tier": "Z"},
            {"price": 0},
            {"name": ""},
        ):
            with self.subTest(update=update):
                self.doc["members"] = [dict(self.card(1, "HKEX"), **update)]
                self.load(ok=False)
        del self.doc["source"]
        self.load(ok=False)
