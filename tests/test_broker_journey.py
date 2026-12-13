"""Cold CLI export, signed daily NAVs and cross-revision reconciliation."""

from __future__ import annotations

import base64
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path

from investment_ledger import db
from investment_ledger.app.uow import connect_readonly
from investment_ledger.broker_journey import statements
from investment_ledger.broker_projection import project, rows
from investment_ledger.broker_store import import_statement
from investment_ledger.research_store import encode


class BrokerJourney(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("cryptography"), "optional signing dependency")
    def test_cli_signed_market_path(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "sequence"
            subprocess.run(
                [sys.executable, "-m", "investment_ledger.wealth_v2", "journey", "--out", str(folder)],
                check=True,
            )
            names = [f"{i:02}.json" for i in range(1, 15)]
            self.assertEqual(sorted(p.name for p in folder.iterdir()), names + ["public.txt"])
            public = Ed25519PublicKey.from_public_bytes(
                base64.b64decode((folder / "public.txt").read_bytes())
            )
            prior = {}
            totals = []
            snapshots = set()
            movements = {"cn": 0, "hk": 0, "us": 0}
            fx_total = 0
            marks = []
            for index, file in enumerate(names):
                envelope = json.loads((folder / file).read_bytes())
                raw = base64.b64decode(envelope["payload"])
                public.verify(base64.b64decode(envelope["signature"]), raw)
                doc = json.loads(raw)
                self.assertIs(doc["demo"], True)
                self.assertEqual(
                    (doc["producer"], doc["scope"], doc["status"]), ("fixture", "family", "verified")
                )
                day = (date(2025, 12, 31) + timedelta(days=index)).isoformat()
                self.assertEqual(doc["statementDate"], day)
                self.assertEqual(doc["asOf"], day + "T15:00:00Z")
                self.assertEqual(doc["revision"], str(index + 1))
                self.assertEqual(doc["fxVersion"], doc["revision"])
                self.assertNotIn(doc["snapshotId"], snapshots)
                snapshots.add(doc["snapshotId"])
                self.assertEqual({a["id"] for a in doc["accounts"]}, {"broker", "second"})
                marks.append({p["exchange"]: p["valuedAt"] for a in doc["accounts"] for p in a["positions"]})
                for account in doc["accounts"]:
                    key = account["id"]
                    net = int(account["netFen"])
                    if not index:
                        self.assertNotIn("marketPnlFen", account)
                        self.assertIsNone(account["flowFen"])
                    else:
                        flow = 200000 if day == "2026-01-06" and key == "broker" else 0
                        self.assertEqual(account["flowFen"], str(flow))
                        fx = int(account["fxEffectFen"])
                        fx_total += fx
                        by_market = account["marketPnlFen"]
                        self.assertEqual(set(by_market), set(movements))
                        self.assertEqual(sum(map(int, by_market.values())), net - prior[key] - flow - fx)
                        for market, amount in by_market.items():
                            movements[market] += int(amount)
                    prior[key] = net
                totals.append(sum(prior.values()))
            self.assertEqual((totals[0], totals[-1]), (7758033, 8920176))
            self.assertEqual(fx_total, -29390)
            self.assertEqual(movements, dict(cn=884000, hk=-49640, us=157173))
            self.assertEqual([m["SSE"] for m in marks[:5]], ["2025-12-31T07:00:00Z"] * 5)
            self.assertEqual(marks[0]["HKEX"], "2025-12-31T04:00:00Z")
            self.assertEqual(marks[0]["NYSE"], "2025-12-30T21:00:00Z")
            self.assertEqual(marks[1]["NYSE"], "2025-12-31T21:00:00Z")
            self.assertEqual(
                marks[1], marks[0] | {"NYSE": "2025-12-31T21:00:00Z", "NYSEARCA": "2025-12-31T21:00:00Z"}
            )

    def test_attribution_requires_exact_set_integer_units_and_known_interval(self):
        sequence = statements()
        m, data = next(sequence)
        m["accounts"][0].update(marketPnlFen=dict(cn="0", hk="0", us="0"), flowFen="0", fxEffectFen="0")
        with self.assertRaisesRegex(ValueError, "incomplete market attribution"):
            project(m, rows(data))
        meta, data = next(sequence)
        for change in (
            dict(flowFen=None),
            dict(fxEffectFen=None),
            dict(marketPnlFen={"cn": "0"}),
            dict(marketPnlFen={"cn": "0", "hk": "0", "us": "1.5"}),
        ):
            with self.subTest(change=change):
                m = deepcopy(meta)
                m["accounts"][0].update(change)
                with self.assertRaises(ValueError):
                    project(m, rows(data))

    def test_one_fen_per_account_offset_rejected_both_preview_and_confirm(self):
        sequence = statements()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger"
            with closing(db.connect(path)) as c:
                db.initialize(c)
                for n in range(2):
                    m, data = next(sequence)
                    raw = encode(m).encode()
                    with closing(connect_readonly(path)) as reader:
                        reader.execute("BEGIN")
                        _, receipt, _ = import_statement(reader, raw, data)
                    if n:
                        for a, delta in zip(m["accounts"], (1, -1)):
                            pnl = a["marketPnlFen"]
                            pnl["cn"] = str(int(pnl["cn"]) + delta)
                        bad = encode(m).encode()
                        with closing(connect_readonly(path)) as reader:
                            reader.execute("BEGIN")
                            with self.assertRaisesRegex(ValueError, "market attribution does not reconcile"):
                                import_statement(reader, bad, data)
                        with self.assertRaisesRegex(ValueError, "market attribution does not reconcile"):
                            import_statement(c, bad, data, confirm=receipt)
                    self.assertEqual(import_statement(c, raw, data, confirm=receipt)[2], "confirmed")
