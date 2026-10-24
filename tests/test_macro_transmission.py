from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from investment_ledger.app.errors import AppError
from investment_ledger.app.ports import Actor, FixedClock
from investment_ledger.db import connect, initialize
from investment_ledger.macro_data import ingest_observations
from investment_ledger.macro_transmission import (
    active_policy_events,
    build_scenario,
    evaluate_transmission,
    record_policy_event,
    scenario_status,
)


class MacroTransmissionFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = connect(Path(self.tmp.name) / "ledger.sqlite3")
        initialize(self.conn)
        self.clock = FixedClock(datetime(2026, 11, 30, tzinfo=timezone.utc))
        self.actor = Actor("transmission-tester")

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def seed_real_yield(self, status: str = "verified") -> None:
        ingest_observations(
            self.conn,
            self.clock,
            self.actor,
            "US_10Y_REAL_YIELD",
            [{
                "period_end": "2026-10-20",
                "revision": 0,
                "value": "2.0",
                "published_at": "2026-10-20T08:00:00+00:00",
                "known_at": "2026-10-20T09:00:00+00:00",
                "source_record_id": "real-yield-20261020",
                "source_name": "synthetic",
                "unit": "percent",
                "verification_status": status,
            }],
        )

    def test_policy_lifecycle_duplicate_and_decay(self) -> None:
        announcement = record_policy_event(
            self.conn,
            {
                "event_id": "policy-1",
                "category": "monetary",
                "issuer": "PBOC",
                "direction": "supportive",
                "stage": "announcement",
                "announced_at": "2026-10-20T08:00:00+00:00",
                "effective_at": None,
                "decay_days": 10,
                "expected_status": "unexpected",
                "affected_sectors": ["bank"],
                "evidence": {"source": "official"},
                "verification_status": "verified",
                "known_at": "2026-10-20T09:00:00+00:00",
                "source_name": "pbc-release",
            }
        )
        self.assertTrue(announcement.created)
        repeat = record_policy_event(
            self.conn,
            {
                "event_id": "policy-1",
                "category": "monetary",
                "issuer": "PBOC",
                "direction": "supportive",
                "stage": "announcement",
                "announced_at": "2026-10-20T08:00:00+00:00",
                "effective_at": None,
                "decay_days": 10,
                "expected_status": "unexpected",
                "affected_sectors": ["bank"],
                "evidence": {"source": "official"},
                "verification_status": "verified",
                "known_at": "2026-10-20T09:00:00+00:00",
                "source_name": "pbc-release",
            }
        )
        self.assertFalse(repeat.created)
        self.assertEqual(1, len(active_policy_events(self.conn, "2026-10-25", "2026-10-26")))
        self.assertEqual(0, len(active_policy_events(self.conn, "2026-11-01", "2026-11-02")))

    def test_policy_requires_source_and_known_time(self) -> None:
        with self.assertRaises(AppError) as ctx:
            record_policy_event(self.conn, {
                "event_id": "bad",
                "category": "monetary",
                "issuer": "PBOC",
                "direction": "supportive",
                "stage": "announcement",
                "known_at": "2026-12-01T00:00:00+00:00",
                "source_name": "",
            })
        self.assertEqual("macro_validation_failed", ctx.exception.code)

    def test_conditional_edge_and_market_regime_gates(self) -> None:
        self.seed_real_yield()
        edge = evaluate_transmission(
            self.conn,
            source="US_10Y_REAL_YIELD",
            target="technology_growth_valuation_pressure",
            market="A_SHARE",
            as_of="2026-10-20",
        )
        self.assertEqual("conditional", edge.sign)
        self.assertIn(edge.status, {"hypothesis", "unverified", "ready"})
        self.assertEqual("economic_hypothesis", edge.validation_status)
        inapplicable = evaluate_transmission(
            self.conn,
            source="US_10Y_REAL_YIELD",
            target="technology_growth_valuation_pressure",
            market="US",
            as_of="2026-10-20",
        )
        self.assertEqual("inapplicable", inapplicable.status)
        missing = evaluate_transmission(
            self.conn,
            source="US_10Y_REAL_YIELD",
            target="technology_growth_valuation_pressure",
            market="A_SHARE",
            as_of="2026-10-19",
        )
        self.assertEqual("incomplete", missing.status)

    def test_unverified_source_does_not_become_ready(self) -> None:
        self.seed_real_yield("unverified")
        result = evaluate_transmission(
            self.conn,
            source="US_10Y_REAL_YIELD",
            target="technology_growth_valuation_pressure",
            market="A_SHARE",
            as_of="2026-10-20",
        )
        self.assertEqual("unverified", result.status)

    def test_scenario_is_deterministic_and_cannot_set_orders(self) -> None:
        kwargs = {
            "scenario_id": "rates-pressure",
            "name": "Rates pressure on growth valuation",
            "trigger_conditions": {"real_yield": "rising"},
            "assumptions": {"lag_days": 30},
            "transmission_path": ["US_10Y_REAL_YIELD", "technology_growth_valuation_pressure"],
            "expected_sector_effects": {"technology": "negative"},
            "company_evidence": ["gross_margin", "order_book"],
            "invalidation_conditions": {"real_yield": "falling"},
            "known_at": "2026-10-20T09:00:00+00:00",
        }
        first = build_scenario(self.conn, **kwargs)
        second = build_scenario(self.conn, **kwargs)
        self.assertEqual(first.inputs_hash, second.inputs_hash)
        self.assertEqual(first.payload_json, second.payload_json)
        self.assertEqual("draft", scenario_status(self.conn, "rates-pressure").status)
        with self.assertRaisesRegex(AppError, "decision permission"):
            build_scenario(
                self.conn,
                **{**kwargs, "scenario_id": "bad-permission", "expected_sector_effects": {"permission": "allowed"}},
            )
        self.assertEqual(0, self.conn.execute("SELECT COUNT(*) FROM decision_orders").fetchone()[0])
        payload = json.loads(first.payload_json)
        self.assertNotIn("decision_orders", payload)


if __name__ == "__main__":
    unittest.main()
