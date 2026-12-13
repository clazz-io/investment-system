"""Synthetic cross-market acceptance. No real prices, identifiers of people or calendars."""

from __future__ import annotations

import base64
import importlib.util
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from investment_ledger import broker_schema, db
from investment_ledger.app import audit
from investment_ledger.app.uow import connect_readonly
from investment_ledger.broker_projection import market_gap, project, rows
from investment_ledger.broker_research import BrokerResearch
from investment_ledger.broker_scalars import decimal, instant
from investment_ledger.broker_store import fetch, import_statement
from investment_ledger.holding_research import instrument_key
from investment_ledger.listing_identity import normalize_listing
from investment_ledger.prices import import_prices_bytes
from investment_ledger.research_pools import preview
from investment_ledger.research_recovery import bundle, restore, validate
from investment_ledger.research_store import encode
from investment_ledger.wealth_v2 import demo, sample
from scripts.backup_db import backup
from scripts.cockpit_demo import run


class Projection(unittest.TestCase):
    def setUp(self):
        self.meta, data = sample("golden")
        self.entries = rows(data)

    def test_three_markets_and_netted_liability(self):
        doc = project(self.meta, self.entries)
        self.assertEqual(doc["status"], "verified")
        (account,) = doc["accounts"]
        self.assertEqual(
            [account[k] for k in ("assetsFen", "debtFen", "netFen")], ["191500", "14000", "177500"]
        )
        self.assertEqual([c["netMinor"] for c in account["native"]], ["20000", "105000", "9000"])
        self.assertEqual(account["positions"][0]["securityId"], "HKEX:00700")
        self.assertEqual(account["positions"][0]["shareClass"], "ORDINARY")
        self.assertEqual(account["positions"][1]["quantity"], "0.5")
        self.entries[2].update(cashMinor="-1000", debtMinor="1000", financing="included")
        (revised,) = project(self.meta, self.entries)["accounts"]
        self.assertEqual(revised["debtFen"], "7000")
        self.assertEqual(revised["netFen"], "177500")
        self.entries[2].update(financing="overdraft")
        with self.assertRaises(ValueError):
            project(self.meta, self.entries)
        self.entries[2].update(financing="separate", debtMinor="0")
        self.assertEqual(project(self.meta, self.entries)["accounts"][0]["netFen"], "177500")

    def test_multi_account_three_market_and_classes(self):
        meta, data = sample("markets")
        entries = rows(data)
        body = project(meta, entries)
        self.assertEqual([a["netFen"] for a in body["accounts"]], ["177500", "90000"])
        p = body["accounts"][1]["positions"]
        self.assertEqual([s["symbol"] for s in p], ["510300", "BRK.B"])
        self.assertIn("模型不适用", p[0]["valuation"])
        hk, us, cn = entries[3], entries[4], entries[6]
        hk.update(shareClass="H")
        us.update(issuerId=hk["issuerId"], shareClass="ADR")
        cn.update(issuerId=hk["issuerId"], shareClass="A", symbol="600001")
        body = project(meta, entries)
        linked = [p for a in body["accounts"] for p in a["positions"] if p["issuerId"] == hk["issuerId"]]
        self.assertEqual(len(set(p["securityId"] for p in linked)), 3)
        self.assertIsNone(linked[1]["adrRatio"])
        self.assertEqual(linked[1]["marketFen"], "70000")
        self.assertIn("缺 ADR", linked[1]["valuation"])
        us["adrRatio"] = "8"
        self.assertEqual(project(meta, entries)["accounts"][0]["netFen"], "177500")

    def test_explicit_demo_isolation_and_independent_quote_currency(self):
        self.assertTrue(project(self.meta, self.entries)["demo"])
        del self.meta["demo"]
        self.assertFalse(project(self.meta, self.entries)["demo"])
        self.meta["demo"] = "false"
        with self.assertRaises(ValueError):
            project(self.meta, self.entries)
        self.meta["demo"] = True
        self.entries[3].update(currency="CNY", shareClass="ETF", price="90")
        self.entries[4].update(shareClass="ETF")
        account = project(self.meta, self.entries)["accounts"][0]
        self.assertEqual(account["netFen"], "177500")
        self.assertEqual([p["shareClass"] for p in account["positions"]], ["ETF", "ETF"])
        self.assertEqual(account["positions"][0]["currency"], "CNY")

    def test_shared_contract_inputs_match_producer(self):
        root = Path(__file__).resolve().parents[1] / "examples/synthetic"
        for kind in ("golden", "m2", "m2-update", "markets"):
            meta, source = sample(kind)
            self.assertEqual(meta, json.loads((root / f"wealth-v2-{kind}-meta.json").read_bytes()))
            self.assertEqual(source, (root / f"wealth-v2-{kind}.csv").read_bytes())

    def test_unknown_is_not_zero(self):
        self.meta["fx"].pop()
        doc = project(self.meta, self.entries)
        self.assertEqual(doc["status"], "partial")
        self.assertIn("missing-fx:USD", doc["gaps"])
        a = doc["accounts"][0]
        self.assertIsNone(a["netFen"])
        self.assertIsNone(a["positions"][1]["marketFen"])
        self.assertEqual(a["positions"][1]["marketMinor"], "10000")
        self.entries[3]["price"] = ""
        self.assertIn("missing-quote:HKEX:00700", project(self.meta, self.entries)["gaps"])
        nav = project(self.meta, [])
        self.assertEqual(nav["status"], "nav_only")
        self.assertIsNone(nav["accounts"][0]["assetsFen"])
        self.assertEqual(nav["accounts"][0]["netFen"], "177500")
        del self.meta["accounts"][0]["navFen"]
        self.assertIn("missing-cash", project(self.meta, [])["gaps"])

    def test_calendar_freshness_and_early_close_across_DST(self):
        self.meta["calendar"][1]["close"] = "2026-01-13T07:30:00Z"
        self.assertEqual(project(self.meta, self.entries)["status"], "stale")
        self.meta["calendar"].pop(1)
        self.assertIn("missing-calendar:NASDAQ:AAPL", project(self.meta, self.entries)["gaps"])
        # Sourced fixture covers a change in offset and a hypothetical half session.
        calendar = {
            ("NYSE", f"2026-03-{d}"): dict(close=t)
            for d, t in [
                ("06", "2026-03-06T16:00:00-05:00"),
                ("07", None),
                ("08", None),
                ("09", "2026-03-09T13:00:00-04:00"),
            ]
        }
        valued = instant("2026-03-06T21:00:00Z")
        self.assertIsNone(market_gap(calendar, "NYSE", valued, instant("2026-03-09T16:59:00Z")))
        self.assertEqual(market_gap(calendar, "NYSE", valued, instant("2026-03-09T17:00:00Z")), "stale")
        self.meta["knownAt"] = "2026-01-13T07:00:00Z"
        with self.assertRaises(ValueError):
            project(self.meta, self.entries)

    def test_cash_bridge_and_split_only_reconcile_once(self):
        a = self.meta["accounts"][0]
        event = dict(at="2026-01-12T15:00:00Z", evidence="synthetic")
        a["activities"] = [
            dict(event, id=kind, kind=kind, amountMinor=amount, currency="USD")
            for kind, amount in (
                ("dividend", "100"),
                ("withholding", "-10"),
                ("fee", "-3"),
                ("interest", "-7"),
            )
        ]
        a["activities"].append(
            dict(
                event,
                id="split",
                kind="split",
                securityId="NASDAQ:AAPL",
                before="0.25",
                ratio="2",
                after="0.5",
            )
        )
        a["cashBridge"] = [dict(currency="USD", openingMinor="920", otherMinor="0")]
        result = project(self.meta, self.entries)["accounts"][0]
        self.assertEqual(result["netFen"], "177500")
        self.assertEqual(len(result["activities"]), 5)
        a["cashBridge"][0]["openingMinor"] = "921"
        with self.assertRaisesRegex(ValueError, "closing cash"):
            project(self.meta, self.entries)
        a["activities"][-1]["ratio"] = "4"
        with self.assertRaisesRegex(ValueError, "split"):
            project(self.meta, self.entries)

    def test_input_bounds_and_source_binding(self):
        for raw in ("0", "NaN", "1e3", "+2", "-1", "1.000000001", "０", 3.1):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                decimal(raw)
        for item in (dict(to="USD"), dict(version="2"), dict(rate="1e7"), dict(at="2026-01-14T01:00:00Z")):
            meta = deepcopy(self.meta)
            meta["fx"][0].update(item)
            with self.assertRaises(ValueError):
                project(meta, self.entries)
        with self.assertRaises(ValueError):
            rows(b"a,a,x\n1,2,3")
        data = sample("golden")[1]
        self.assertEqual(rows(data.replace(b"symbol", b"ticker", 1), dict(symbol="ticker")), self.entries)
        self.entries[3]["price"] = "101"
        with self.assertRaisesRegex(ValueError, "reconcile"):
            project(self.meta, self.entries)

    def test_cross_market_identity_and_exchange_suffixes(self):
        self.assertEqual(normalize_listing("HKEX", "00700.HK"), ("HKEX", "00700"))
        self.assertEqual(instrument_key("BRK.B", "NYSE"), ("NYSE", "BRK.B"))
        self.assertNotEqual(normalize_listing("NYSE", "ABC"), normalize_listing("NASDAQ", "ABC"))
        for ex, sym in [
            ("NYSE", "ABC.HK"),
            ("HKEX", "00700.SZ"),
            ("NYSE", "BRK.B.HK"),
            ("SZSE", "00700"),
            ("UNKNOWN", "ABCD"),
            ("HKEX", "123456"),
        ]:
            with self.assertRaises(ValueError):
                normalize_listing(ex, sym)
        pool = dict(
            pool="demo",
            version=1,
            source="synthetic",
            members=[
                dict(exchange=x, code=c, name="demo", group="watch", stage="draft")
                for x, c in (("NASDAQ", "AAPL"), ("NYSE", "BRK.B"), ("HKEX", "00700"))
            ],
        )
        doc, _ = preview(encode(pool))
        self.assertEqual(len(doc["members"]), 3)


class Storage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "accounts.sqlite3"
        self.conn = db.connect(self.path)
        self.addCleanup(self.conn.close)
        db.initialize(self.conn)

    def test_legacy_rejection_atomicity(self):
        for symbol, exchange in [
            ("00700.HK", ""),
            ("00700", ""),
            ("000700", "HKEX"),
            ("600001.SZ", ""),
            ("sz600001", ""),
            ("AAPL", ""),
            ("BRK.B", ""),
        ]:
            data = (
                "symbol,exchange,date,high,low,close\n600001,SH,2026-01-13,1,1,1\n"
                + f"{symbol},{exchange},2026-01-13,1,1,1\n"
            ).encode()
            with self.subTest(symbol=symbol), self.assertRaises(ValueError):
                import_prices_bytes(self.conn, "mock", data)
            self.assertEqual(0, self.conn.execute("SELECT COUNT(*) FROM market_prices").fetchone()[0])
            self.assertEqual(0, self.conn.execute("SELECT COUNT(*) FROM instruments").fetchone()[0])

    def preview(self, meta, data):
        with closing(connect_readonly(self.path)) as readonly:
            readonly.execute("BEGIN")
            body, receipt, mode = import_statement(readonly, meta, data)
            self.assertEqual(mode, "preview")
            return body, receipt

    def test_concurrent_retry_conflict_frozen_versions_and_recovery(self):
        meta, data = sample("m2")
        raw = encode(meta).encode()
        _, receipt = self.preview(raw, data)
        with closing(db.connect(self.root / "other.db")) as other:
            db.initialize(other)
            with self.assertRaisesRegex(ValueError, "receipt"):
                import_statement(other, raw, data, confirm=receipt)

        def save(_):
            with closing(db.connect(self.path)) as conn:
                return import_statement(conn, raw, data, confirm=receipt)[2]

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertCountEqual(pool.map(save, range(4)), ["confirmed"] + ["replayed"] * 3)
        with self.assertRaises(ValueError):
            save_raw = raw.replace(b"synthetic", b"changed")
            import_statement(self.conn, save_raw, data, confirm=receipt)
        meta2, data2 = sample("m2-update")
        with self.assertRaisesRegex(ValueError, "FX version"):
            wrong = deepcopy(meta2)
            wrong["fxVersion"] = wrong["fx"][0]["version"] = "1"
            self.preview(encode(wrong).encode(), data2)
        raw2 = encode(meta2).encode()
        _, receipt2 = self.preview(raw2, data2)
        with self.assertRaises(ValueError):
            import_statement(self.conn, raw2, data2, confirm=receipt)
        import_statement(self.conn, raw2, data2, confirm=receipt2)
        self.assertEqual(fetch(self.conn, "fixture", "family", 1)["accounts"][0]["netFen"], "230000")
        self.assertEqual(fetch(self.conn, "fixture", "family", 2)["accounts"][0]["netFen"], "240000")
        for sql in [
            "DELETE FROM broker_statements",
            "UPDATE broker_statements SET scope='other'",
            "INSERT OR REPLACE INTO broker_statements SELECT * FROM broker_statements",
        ]:
            with self.assertRaises(sqlite3.IntegrityError), self.conn:
                self.conn.execute(sql)
        self.assertTrue(audit.verify(self.conn).ok)
        self.assertEqual(
            2, self.conn.execute("SELECT count(*) FROM audit_log WHERE action='broker.confirm'").fetchone()[0]
        )
        root = self.root / "bundle"
        bundle(self.path, root, backup)
        restored = self.root / "restored.sqlite3"
        restore(root, restored, backup)
        with closing(connect_readonly(restored)) as c:
            self.assertEqual("ok", validate(c)["status"])
            self.assertEqual(fetch(self.conn, "fixture", "family", 1), fetch(c, "fixture", "family", 1))

    def test_previous_v7_backed_up_and_migrated(self):
        with closing(db.connect(self.root / "v7.db")) as old:
            with patch.object(db, "_migration_steps", return_value=db._migration_steps()[:-1]):
                db.initialize(old)
            self.assertEqual("7", db._schema_version(old))
            db.initialize(old)
            db.initialize(old)
            broker_schema.verify(old)
            self.assertEqual("8", db._schema_version(old))
        prior = next(self.root.glob("backups/pre-v8-*.bundle"))
        restore(prior, self.root / "pre-upgrade.sqlite3", backup)
        with closing(connect_readonly(self.root / "pre-upgrade.sqlite3")) as c:
            self.assertEqual("7", db._schema_version(c))

    def test_us_security_uses_real_registry_and_rejects_inapplicable_model(self):
        from investment_ledger.app.commands.cockpit import command
        from investment_ledger.research_store import Book
        from investment_ledger.valuation_records import calculate
        from scripts.cockpit_demo import now

        folder = self.root / "issuer"
        info = run(folder)
        with closing(db.connect(folder / "research.sqlite3")) as conn:
            book = Book(conn, now())
            ref = book.get("company", info["company"])["data"]["proof"]["subject_ref"]
            payload = dict(
                company_id=info["company"],
                name="Fixture issuer",
                business="synthetic",
                industry="ordinary_nonfinancial",
                evidence_id=ref["object_id"],
                reason="synthetic US receipt",
                mappings=[
                    dict(
                        exchange="NASDAQ",
                        code="AAPL",
                        share_class="ADR",
                        valid_from="2024-01-01T00:00:00Z",
                        status="verified",
                        economic_rights="receipt_ratio_unconfirmed",
                    )
                ],
            )
            receipt = command(conn, "identity-review", payload)
            command(conn, "identity-review", payload, confirm=receipt["confirmation_digest"], key="adr")
            registry = BrokerResearch(conn, now())
            item = dict(
                exchange="NASDAQ",
                symbol="AAPL",
                shareClass="ADR",
                currency="USD",
                issuerId="fixture",
                valuation="ADR",
            )
            registry.enrich(item, "ADR")
            self.assertEqual(item["researchCompanyId"], info["company"])
            self.assertTrue(item["judgments"])
            self.assertEqual(item["valuation"], "ADR")
            with self.assertRaisesRegex(ValueError, "unsupported_model"):
                calculate(
                    registry.book,
                    dict(
                        valuation_at=registry.book.at,
                        period_end="2024-12-31",
                        analysis_level="L2",
                        security_id=item["researchSecurityId"],
                    ),
                )

    def test_real_research_link_counterexample_and_no_fabricated_valuation(self):
        root = self.root / "research"
        info = run(root)
        with closing(connect_readonly(root / "research.sqlite3")) as c:
            c.execute("BEGIN")
            registry = BrokerResearch(c, info["as_of"])
            item = dict(
                exchange="HKEX",
                symbol="00001",
                shareClass="H",
                currency="HKD",
                issuerId="fixture",
                valuation="尚无核准估值",
            )
            registry.enrich(item, None)
            self.assertEqual(item["researchCompanyId"], info["company"])
            self.assertTrue(item["judgments"][0]["source"])
            self.assertIn("material_counterexample", item["review"])
            item.update(shareClass="ORDINARY")
            with self.assertRaisesRegex(ValueError, "terms conflict"):
                registry.enrich(item, None)

    @unittest.skipUnless(importlib.util.find_spec("cryptography"), "install investment-ledger[wealth]")
    def test_signed_demo_bundle(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        folder = self.root / "demo"
        demo(folder)
        public = Ed25519PublicKey.from_public_bytes(base64.b64decode((folder / "public.txt").read_bytes()))
        for name in ["m2", "m2-update", "golden", "markets"]:
            obj = json.loads((folder / f"{name}.json").read_bytes())
            payload = base64.b64decode(obj["payload"])
            public.verify(base64.b64decode(obj["signature"]), payload)
            self.assertEqual(json.loads(payload)["status"], "verified")
