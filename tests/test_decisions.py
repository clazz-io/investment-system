from __future__ import annotations

import json
from contextlib import redirect_stdout
from datetime import datetime
from io import StringIO
from unittest.mock import patch
import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path

from investment_ledger.db import connect, initialize
from investment_ledger.decisions import freeze_decision_packet, prepare_decision_context


class DecisionFreezeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.conn = connect(self.root / "ledger.sqlite3")
        initialize(self.conn)
        with self.conn:
            self.conn.execute(
                "INSERT INTO accounts(account_id, broker, created_at) VALUES('a1', 'fixture', '2026-08-01T00:00:00+00:00')"
            )
            self.conn.execute(
                "INSERT INTO instruments(symbol, exchange, name) VALUES('601567', 'SH', 'Fixture Holding')"
            )
            self.conn.execute(
                "INSERT INTO instruments(symbol, exchange, name) VALUES('000682', 'SZ', 'Fixture Watch')"
            )
            self.conn.execute(
                "INSERT INTO instruments(symbol, exchange, name) VALUES('000001', 'SZ', 'Outside')"
            )
            self.conn.execute(
                "INSERT INTO account_snapshots(account_id, as_of_date, net_asset, cash, verification_status) "
                "VALUES('a1', '2026-08-08', '100000', '20000', 'verified')"
            )
            self.conn.execute(
                "INSERT INTO account_snapshot_positions(account_id, as_of_date, symbol, name, quantity, market_value, verification_status) "
                "VALUES('a1', '2026-08-08', '601567', 'Fixture Holding', '100', '80000', 'verified')"
            )
            self.conn.execute(
                "INSERT INTO universe_snapshots(snapshot_id, week_start, cutoff_ts, account_id, holdings_as_of, "
                "source_hashes_json, content_sha256, schema_version, verification_status, created_at) "
                "VALUES('universe_fixture', '2026-08-10', '2026-08-10T15:30:00+08:00', 'a1', '2026-08-08', "
                "'{}', 'universe-hash', '1', 'verified', '2026-08-10T07:30:00+00:00')"
            )
            self.conn.execute(
                "INSERT INTO exchange_calendar(exchange, trade_date, is_open, source, verification_status) "
                "VALUES('SSE', '2026-08-11', 1, 'fixture', 'verified')"
            )
            self.conn.executemany(
                "INSERT INTO universe_members(snapshot_id, symbol, name, stage, source, eligible, classification_status) "
                "VALUES('universe_fixture', ?, ?, ?, 'fixture', ?, ?)",
                [
                    ('601567', 'Fixture Holding', 'holding', 1, 'verified'),
                    ('000682', 'Fixture Watch', 'watch', 1, 'verified'),
                    ('000001', 'Outside', 'watch', 0, 'unverified'),
                ],
            )
            self.conn.execute(
                "INSERT INTO rule_versions(rule_id, rules_json, rules_sha256, created_at) "
                "VALUES('rule_fixture', '{\"limit\":\"0.08\"}', 'rule-hash', '2026-08-01T00:00:00+00:00')"
            )
            self.conn.execute(
                "INSERT INTO market_prices(symbol, trade_date, open, high, low, close, source) "
                "VALUES('601567', '2026-08-08', '14.00', '14.20', '13.80', '14.10', 'fixture')"
            )
            self.conn.execute(
                "INSERT INTO market_prices(symbol, trade_date, open, high, low, close, source) "
                "VALUES('601567', '2026-08-12', '15.00', '15.20', '14.80', '15.10', 'future')"
            )
            self.conn.execute(
                "INSERT INTO instrument_classifications(classification_id, symbol, valid_from, stock_type, framework_bucket, "
                "verification_status, source) VALUES('class-current', '601567', '2020-01-01', 'equity', 'core', 'verified', 'fixture')"
            )
            self.conn.execute(
                "INSERT INTO instrument_classifications(classification_id, symbol, valid_from, stock_type, framework_bucket, "
                "verification_status, source) VALUES('class-future', '601567', '2026-08-12', 'future', 'future', 'verified', 'future')"
            )

            self.conn.execute(
                "INSERT INTO import_batches(batch_id, account_id, broker, source_path, file_sha256, imported_at, status) "
                "VALUES ('fixture-batch','a1','fixture','fixture.csv','early','2026-08-09T00:00:00Z','success')"
            )
            self.conn.execute("UPDATE account_snapshots SET source_batch_id='fixture-batch'")
            self.conn.execute("UPDATE account_snapshot_positions SET source_batch_id='fixture-batch'")
            self.conn.execute("UPDATE market_prices SET ingested_at='2026-08-09T00:00:00Z'")
            self.conn.execute("UPDATE instrument_classifications SET known_at='2026-08-09T00:00:00Z'")

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def packet(self, **overrides: object) -> dict[str, object]:
        packet: dict[str, object] = {
            'schema_version': 1,
            'as_of_date': '2026-08-10',
            'cutoff_ts': '2026-08-10T15:30:00+08:00',
            'execution_cutoff_ts': '2026-08-11T09:15:00+08:00',
            'next_session_date': '2026-08-11',
            'universe_snapshot_id': 'universe_fixture',
            'rule_id': 'rule_fixture',
            'intent_source': 'model',
            'model': {'provider': 'local', 'id': 'shadow-v1', 'settings': {}},
            'evidence': [
                {
                    'scope_type': 'account', 'scope_id': 'a1', 'signal_type': 'account_gate',
                    'payload': {'status': 'green'}, 'verification_status': 'verified', 'source': 'fixture',
                },
                {
                    'scope_type': 'symbol', 'scope_id': '601567', 'signal_type': 'classification_gate',
                    'payload': {'status': 'verified'}, 'verification_status': 'verified', 'source': 'fixture',
                },
            ],
            'orders': [self.buy_order()],
        }
        packet.update(overrides)
        return packet

    @staticmethod
    def buy_order(**overrides: object) -> dict[str, object]:
        order: dict[str, object] = {
            'track': 'shadow', 'sequence_no': 1, 'symbol': '601567', 'action': 'buy',
            'trade_type': 'swing', 'permission': 'allowed', 'target_weight': '0.05',
            'max_weight': '0.08', 'risk_budget_r': '0.004', 'stress_stop_price': '14.00',
            'max_open_gap_pct': '0.03', 'logic_invalidation': 'order growth thesis invalidated',
            'valid_from': '2026-08-11', 'valid_until': '2026-08-11',
            'reason_codes': ['account_green', 'within_position_limit'], 'evidence_indexes': [0, 1],
            'verification_status': 'verified',
        }
        order.update(overrides)
        return order

    def write_packet(self, payload: dict[str, object], name: str = 'packet.json') -> Path:
        path = self.root / name
        path.write_text(json.dumps(payload), encoding='utf-8')
        return path

    def test_verified_eligible_buy_freezes_ready_order_with_stable_evidence(self) -> None:
        result = freeze_decision_packet(
            self.conn, self.write_packet(self.packet()), '2026-08-11T08:00:00+08:00'
        )

        self.assertEqual('ready', result.status)
        self.assertEqual('verified', result.verification_status)
        self.assertFalse(result.duplicate)
        self.assertEqual('allowed', result.orders[0].permission)
        self.assertEqual(('account_green', 'within_position_limit'), result.orders[0].reason_codes)
        self.assertEqual(2, len(result.orders[0].evidence_snapshot_ids))
        self.assertEqual(2, self.conn.execute('SELECT COUNT(*) FROM decision_snapshots').fetchone()[0])
        self.assertEqual('2026-08-10T15:30:00+08:00', self.conn.execute(
            "SELECT available_at FROM decision_snapshots WHERE snapshot_id = ?",
            (result.orders[0].evidence_snapshot_ids[0],),
        ).fetchone()[0])

    def test_outside_frozen_universe_is_persisted_as_unverified(self) -> None:
        payload = self.packet(orders=[self.buy_order(symbol='000001')])
        result = freeze_decision_packet(
            self.conn, self.write_packet(payload), '2026-08-11T08:00:00+08:00'
        )

        self.assertEqual('unverified', result.verification_status)
        self.assertEqual('unverified', result.orders[0].permission)
        self.assertIn('outside_frozen_universe', result.orders[0].reason_codes)

    def test_buy_missing_verified_evidence_or_stop_is_unverified_but_hold_and_risk_exit_remain(self) -> None:
        unverified_evidence = [
            {**self.packet()['evidence'][0], 'verification_status': 'unverified'},
            {**self.packet()['evidence'][1], 'verification_status': 'unverified'},
        ]
        unverified_evidence.append({
            'scope_type': 'symbol', 'scope_id': '601567', 'signal_type': 'risk_exit_gate',
            'payload': {'status': 'triggered'}, 'verification_status': 'verified', 'source': 'fixture',
        })
        payload = self.packet(
            evidence=unverified_evidence,
            orders=[
                self.buy_order(stress_stop_price=None, logic_invalidation=None),
                self.buy_order(sequence_no=2, action='hold', target_weight=None, max_weight=None,
                               risk_budget_r=None, stress_stop_price=None, max_open_gap_pct=None,
                               logic_invalidation=None, evidence_indexes=[]),
                self.buy_order(sequence_no=3, action='exit', trade_type='risk_exit', target_weight=None, max_weight=None,
                               risk_budget_r=None, stress_stop_price=None, max_open_gap_pct=None,
                               logic_invalidation='risk threshold breached', evidence_indexes=[2],
                               reason_codes=['risk_limit_breached']),
            ],
        )
        result = freeze_decision_packet(
            self.conn, self.write_packet(payload), '2026-08-11T08:00:00+08:00'
        )

        self.assertEqual('unverified', result.orders[0].permission)
        self.assertIn('missing_stress_stop_price', result.orders[0].reason_codes)
        self.assertIn('unverified_account_evidence', result.orders[0].reason_codes)
        self.assertEqual('allowed', result.orders[1].permission)
        self.assertEqual('allowed', result.orders[2].permission)

    def test_verified_nonpassing_gate_blocks_buy_but_preserves_verified_partial_permission(self) -> None:
        evidence = self.packet()['evidence']
        assert isinstance(evidence, list)
        evidence[0]['payload'] = {'status': 'red'}
        blocked = freeze_decision_packet(
            self.conn, self.write_packet(self.packet(evidence=evidence)), '2026-08-11T08:00:00+08:00'
        )
        self.assertEqual('blocked', blocked.orders[0].permission)
        self.assertEqual('verified', blocked.orders[0].verification_status)

        partial = freeze_decision_packet(
            self.conn,
            self.write_packet(self.packet(orders=[self.buy_order(track='actual', permission='partial')]), 'partial.json'),
            '2026-08-11T08:01:00+08:00',
        )
        self.assertEqual('partial', partial.orders[0].permission)
        self.assertEqual('verified', partial.orders[0].verification_status)

    def test_boolean_schema_version_and_evidence_available_after_cutoff_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, 'schema_version'):
            freeze_decision_packet(
                self.conn, self.write_packet(self.packet(schema_version=True)), '2026-08-11T08:00:00+08:00'
            )
        with self.assertRaisesRegex(ValueError, 'schema_version'):
            freeze_decision_packet(
                self.conn, self.write_packet(self.packet(schema_version=1.0)), '2026-08-11T08:00:00+08:00'
            )
        evidence = self.packet()['evidence']
        assert isinstance(evidence, list)
        evidence[0]['available_at'] = '2026-08-10T15:30:01+08:00'
        with self.assertRaisesRegex(ValueError, 'availability after cutoff'):
            freeze_decision_packet(
                self.conn, self.write_packet(self.packet(evidence=evidence)), '2026-08-11T08:00:00+08:00'
            )

    def test_subsecond_evidence_after_cutoff_is_rejected(self) -> None:
        evidence = self.packet()['evidence']
        assert isinstance(evidence, list)
        evidence[0]['available_at'] = '2026-08-10T15:30:00.500+08:00'
        with self.assertRaisesRegex(ValueError, 'availability after cutoff'):
            freeze_decision_packet(
                self.conn, self.write_packet(self.packet(evidence=evidence)), '2026-08-11T08:00:00+08:00'
            )

    def test_future_evidence_is_rejected_before_any_batch_is_stored(self) -> None:
        evidence = self.packet()['evidence']
        assert isinstance(evidence, list)
        evidence[0]['as_of_date'] = '2026-08-11'
        with self.assertRaisesRegex(ValueError, 'future evidence'):
            freeze_decision_packet(
                self.conn, self.write_packet(self.packet(evidence=evidence)), '2026-08-11T08:00:00+08:00'
            )
        self.assertEqual(0, self.conn.execute('SELECT COUNT(*) FROM decision_batches').fetchone()[0])

    def test_late_packet_is_stored_but_cannot_produce_executable_orders(self) -> None:
        result = freeze_decision_packet(
            self.conn, self.write_packet(self.packet()), '2026-08-11T09:16:00+08:00'
        )

        self.assertEqual('late', result.status)
        self.assertEqual('unverified', result.verification_status)
        self.assertEqual('unverified', result.orders[0].permission)
        self.assertIn('late_packet', result.orders[0].reason_codes)

    def test_late_empty_packet_is_unverified_and_hashes_differently_from_ready(self) -> None:
        payload = self.packet(
            intent_source='pretrade-plan', tracks=['filtered'], orders=[]
        )
        late_conn = connect(self.root / 'late-empty-ledger.sqlite3')
        try:
            self.conn.backup(late_conn)
            ready = freeze_decision_packet(
                self.conn, self.write_packet(payload, 'ready-empty.json'),
                '2026-08-11T08:00:00+08:00',
            )
            late = freeze_decision_packet(
                late_conn, self.write_packet(payload, 'late-empty.json'),
                '2026-08-11T09:16:00+08:00',
            )

            self.assertEqual('verified', ready.verification_status)
            self.assertEqual('late', late.status)
            self.assertEqual('unverified', late.verification_status)
            ready_hash = self.conn.execute(
                'SELECT output_sha256 FROM decision_batches WHERE batch_id = ?',
                (ready.batch_id,),
            ).fetchone()[0]
            late_row = late_conn.execute(
                'SELECT output_sha256, verification_status FROM decision_batches WHERE batch_id = ?',
                (late.batch_id,),
            ).fetchone()
            self.assertEqual('unverified', late_row['verification_status'])
            self.assertNotEqual(ready_hash, late_row['output_sha256'])
        finally:
            late_conn.close()

    def test_compatible_late_correction_is_audit_only(self) -> None:
        first = freeze_decision_packet(
            self.conn,
            self.write_packet(
                self.packet(intent_source='pretrade-plan', tracks=['filtered'], orders=[]),
                'late-correction-target.json',
            ),
            '2026-08-11T08:00:00+08:00',
        )
        correction = freeze_decision_packet(
            self.conn,
            self.write_packet(
                self.packet(
                    intent_source='pretrade-plan', tracks=['filtered'], orders=[],
                    supersedes_batch_id=first.batch_id,
                ),
                'compatible-late-correction.json',
            ),
            '2026-08-11T09:16:00+08:00',
        )

        self.assertEqual('late', correction.status)
        self.assertEqual('unverified', correction.verification_status)
        self.assertEqual('ready', self.conn.execute(
            'SELECT status FROM decision_batches WHERE batch_id = ?', (first.batch_id,)
        ).fetchone()[0])
        self.assertEqual(first.batch_id, self.conn.execute(
            "SELECT batch_id FROM decision_active_slots WHERE as_of_date = '2026-08-10' AND track = 'filtered'"
        ).fetchone()[0])
        self.assertEqual(first.batch_id, self.conn.execute(
            'SELECT supersedes_batch_id FROM decision_batches WHERE batch_id = ?',
            (correction.batch_id,),
        ).fetchone()[0])

    def test_incompatible_late_correction_rolls_back_batch_and_evidence(self) -> None:
        first = freeze_decision_packet(
            self.conn,
            self.write_packet(
                self.packet(intent_source='pretrade-plan', tracks=['filtered'], orders=[]),
                'incompatible-target.json',
            ),
            '2026-08-11T08:00:00+08:00',
        )
        evidence = self.packet()['evidence']
        assert isinstance(evidence, list)
        evidence.append({
            'scope_type': 'symbol', 'scope_id': '000682', 'signal_type': 'late_unique_gate',
            'payload': {'status': 'green'}, 'verification_status': 'verified',
            'source': 'late-unique-fixture',
        })
        before = (
            self.conn.execute('SELECT COUNT(*) FROM decision_batches').fetchone()[0],
            self.conn.execute('SELECT COUNT(*) FROM decision_snapshots').fetchone()[0],
        )

        with self.assertRaisesRegex(ValueError, 'replacement tracks'):
            freeze_decision_packet(
                self.conn,
                self.write_packet(
                    self.packet(
                        intent_source='pretrade-plan', tracks=['shadow'], orders=[],
                        evidence=evidence, supersedes_batch_id=first.batch_id,
                    ),
                    'incompatible-late-correction.json',
                ),
                '2026-08-11T09:16:00+08:00',
            )

        after = (
            self.conn.execute('SELECT COUNT(*) FROM decision_batches').fetchone()[0],
            self.conn.execute('SELECT COUNT(*) FROM decision_snapshots').fetchone()[0],
        )
        self.assertEqual(before, after)
        self.assertEqual('ready', self.conn.execute(
            'SELECT status FROM decision_batches WHERE batch_id = ?', (first.batch_id,)
        ).fetchone()[0])
        self.assertEqual(first.batch_id, self.conn.execute(
            "SELECT batch_id FROM decision_active_slots WHERE as_of_date = '2026-08-10' AND track = 'filtered'"
        ).fetchone()[0])

    def test_raw_retry_stays_duplicate_while_isolated_late_first_receipt_has_new_output(self) -> None:
        late_conn = connect(self.root / 'late-ledger.sqlite3')
        try:
            self.conn.backup(late_conn)
            ready = freeze_decision_packet(self.conn, self.write_packet(self.packet()), '2026-08-11T08:00:00+08:00')
            exact_retry = freeze_decision_packet(self.conn, self.write_packet(self.packet(), 'late-copy.json'), '2026-08-11T09:16:00+08:00')
            late = freeze_decision_packet(late_conn, self.write_packet(self.packet(), 'late-first.json'), '2026-08-11T09:16:00+08:00')
            ready_hash = self.conn.execute('SELECT output_sha256 FROM decision_batches WHERE batch_id = ?', (ready.batch_id,)).fetchone()[0]
            late_hash = late_conn.execute('SELECT output_sha256 FROM decision_batches WHERE batch_id = ?', (late.batch_id,)).fetchone()[0]
            self.assertNotEqual(ready.batch_id, late.batch_id)
            self.assertTrue(exact_retry.duplicate)
            self.assertEqual('ready', exact_retry.status)
            self.assertEqual('late', late.status)
            self.assertNotEqual(ready_hash, late_hash)
        finally:
            late_conn.close()

    def test_identical_content_is_idempotent_and_conflicting_active_track_fails(self) -> None:
        first = freeze_decision_packet(
            self.conn, self.write_packet(self.packet()), '2026-08-11T08:00:00+08:00'
        )
        duplicate = freeze_decision_packet(
            self.conn, self.write_packet(self.packet(), 'duplicate.json'), '2026-08-11T08:00:00+08:00'
        )
        conflicting = self.packet(orders=[self.buy_order(reason_codes=['different_reason'])])

        self.assertTrue(duplicate.duplicate)
        self.assertEqual(first.batch_id, duplicate.batch_id)
        with self.assertRaisesRegex(ValueError, 'conflicting active decision batch'):
            freeze_decision_packet(
                self.conn, self.write_packet(conflicting, 'conflict.json'), '2026-08-11T08:00:00+08:00'
            )

    def test_empty_packet_declares_tracks_and_claims_active_slots(self) -> None:
        payload = self.packet(
            intent_source='pretrade-plan',
            tracks=['shadow', 'filtered'],
            orders=[],
        )

        result = freeze_decision_packet(
            self.conn, self.write_packet(payload, 'empty-plan.json'), '2026-08-11T08:00:00+08:00'
        )

        self.assertEqual((), result.orders)
        self.assertEqual('verified', result.verification_status)
        generation = json.loads(self.conn.execute(
            'SELECT generation_json FROM decision_batches WHERE batch_id = ?', (result.batch_id,)
        ).fetchone()[0])
        self.assertEqual(['filtered', 'shadow'], generation['tracks'])
        slots = self.conn.execute(
            'SELECT track FROM decision_active_slots WHERE batch_id = ? ORDER BY track', (result.batch_id,)
        ).fetchall()
        self.assertEqual(['filtered', 'shadow'], [row['track'] for row in slots])

    def test_packet_tracks_reject_empty_implicit_duplicate_and_order_mismatch(self) -> None:
        invalid_packets = (
            (self.packet(intent_source='pretrade-plan', orders=[]), 'nonempty explicit tracks'),
            (self.packet(tracks=['shadow', 'shadow']), 'unique'),
            (self.packet(tracks=['filtered']), 'declared tracks'),
        )
        for index, (payload, message) in enumerate(invalid_packets):
            with self.subTest(index=index), self.assertRaisesRegex(ValueError, message):
                freeze_decision_packet(
                    self.conn,
                    self.write_packet(payload, f'invalid-tracks-{index}.json'),
                    '2026-08-11T08:00:00+08:00',
                )

    def test_supersession_compares_declared_tracks_for_empty_batches(self) -> None:
        first = freeze_decision_packet(
            self.conn,
            self.write_packet(
                self.packet(intent_source='pretrade-plan', tracks=['filtered'], orders=[]),
                'empty-first.json',
            ),
            '2026-08-11T08:00:00+08:00',
        )
        replacement = freeze_decision_packet(
            self.conn,
            self.write_packet(
                self.packet(
                    intent_source='pretrade-plan', tracks=['filtered'], orders=[],
                    supersedes_batch_id=first.batch_id,
                ),
                'empty-replacement.json',
            ),
            '2026-08-11T08:01:00+08:00',
        )

        self.assertEqual('ready', replacement.status)
        self.assertEqual('superseded', self.conn.execute(
            'SELECT status FROM decision_batches WHERE batch_id = ?', (first.batch_id,)
        ).fetchone()[0])

    def test_order_validity_cannot_start_before_next_session(self) -> None:
        with self.assertRaisesRegex(ValueError, 'valid_from.*next_session_date'):
            freeze_decision_packet(
                self.conn,
                self.write_packet(self.packet(orders=[self.buy_order(valid_from='2026-08-10')])),
                '2026-08-11T08:00:00+08:00',
            )

    def test_invalid_received_at_is_rejected_before_exact_raw_duplicate_lookup(self) -> None:
        path = self.write_packet(self.packet())
        freeze_decision_packet(self.conn, path, '2026-08-11T08:00:00+08:00')

        with self.assertRaisesRegex(ValueError, 'received_at'):
            freeze_decision_packet(self.conn, path, 'not-a-timestamp')

    def test_equal_timestamp_contradictory_selected_gates_fail_closed_in_either_order(self) -> None:
        def packet_with(account_statuses: list[str]) -> dict[str, object]:
            evidence = [
                {
                    'scope_type': 'account', 'scope_id': 'a1', 'signal_type': 'account_gate',
                    'payload': {'status': status}, 'verification_status': 'verified', 'source': 'fixture',
                    'available_at': '2026-08-10T15:00:00+08:00',
                }
                for status in account_statuses
            ]
            evidence.append({
                'scope_type': 'symbol', 'scope_id': '601567', 'signal_type': 'classification_gate',
                'payload': {'status': 'verified'}, 'verification_status': 'verified', 'source': 'fixture',
            })
            return self.packet(evidence=evidence, orders=[self.buy_order(evidence_indexes=[0, 1, 2])])

        reverse = connect(self.root / 'reverse-ledger.sqlite3')
        try:
            self.conn.backup(reverse)
            first = freeze_decision_packet(self.conn, self.write_packet(packet_with(['green', 'red']), 'green-red.json'), '2026-08-11T08:00:00+08:00')
            second = freeze_decision_packet(reverse, self.write_packet(packet_with(['red', 'green']), 'red-green.json'), '2026-08-11T08:00:00+08:00')
            self.assertEqual('unverified', first.orders[0].permission)
            self.assertEqual('unverified', second.orders[0].permission)
            self.assertIn('conflicting_account_evidence', first.orders[0].reason_codes)
            self.assertIn('conflicting_account_evidence', second.orders[0].reason_codes)
        finally:
            reverse.close()

    def test_on_time_correction_supersedes_previous_batch(self) -> None:
        first = freeze_decision_packet(
            self.conn, self.write_packet(self.packet()), '2026-08-11T08:00:00+08:00'
        )
        corrected = self.packet(
            supersedes_batch_id=first.batch_id,
            orders=[self.buy_order(reason_codes=['corrected_reason'])],
        )
        result = freeze_decision_packet(
            self.conn, self.write_packet(corrected, 'corrected.json'), '2026-08-11T08:10:00+08:00'
        )

        self.assertEqual('ready', result.status)
        self.assertEqual('superseded', self.conn.execute(
            'SELECT status FROM decision_batches WHERE batch_id = ?', (first.batch_id,)
        ).fetchone()[0])

    def test_supersession_requires_the_complete_prior_track_set(self) -> None:
        first = freeze_decision_packet(
            self.conn,
            self.write_packet(self.packet(orders=[
                self.buy_order(track='actual'), self.buy_order(track='shadow', sequence_no=2),
            ])),
            '2026-08-11T08:00:00+08:00',
        )
        with self.assertRaisesRegex(ValueError, 'replacement tracks'):
            freeze_decision_packet(
                self.conn,
                self.write_packet(self.packet(
                    supersedes_batch_id=first.batch_id,
                    orders=[self.buy_order(track='actual', reason_codes=['corrected'])],
                ), 'incomplete-correction.json'),
                '2026-08-11T08:01:00+08:00',
            )

    def test_hold_track_and_risk_exit_contract_are_canonical(self) -> None:
        with self.assertRaisesRegex(ValueError, 'hold track'):
            freeze_decision_packet(
                self.conn, self.write_packet(self.packet(orders=[self.buy_order(track='hold')])),
                '2026-08-11T08:00:00+08:00',
            )
        with self.assertRaisesRegex(ValueError, 'risk_exit'):
            freeze_decision_packet(
                self.conn, self.write_packet(self.packet(orders=[self.buy_order(
                    action='exit', trade_type='risk_exit', target_weight=None, max_weight=None,
                    risk_budget_r=None, stress_stop_price=None, max_open_gap_pct=None,
                    logic_invalidation='', reason_codes=[], evidence_indexes=[],
                )])), '2026-08-11T08:00:00+08:00'
            )

        evidence = self.packet()['evidence']
        assert isinstance(evidence, list)
        evidence.append({
            'scope_type': 'symbol', 'scope_id': '601567', 'signal_type': 'risk_exit_gate',
            'payload': {'status': 'triggered'}, 'verification_status': 'verified', 'source': 'fixture',
        })
        result = freeze_decision_packet(
            self.conn, self.write_packet(self.packet(evidence=evidence, orders=[self.buy_order(
                action='exit', trade_type='risk_exit', target_weight=None, max_weight=None,
                risk_budget_r=None, stress_stop_price=None, max_open_gap_pct=None,
                logic_invalidation='risk threshold breached', reason_codes=['risk_limit_breached'],
                evidence_indexes=[2],
            )]), 'risk-exit.json'), '2026-08-11T08:00:00+08:00'
        )
        self.assertEqual('allowed', result.orders[0].permission)

    def test_risk_exit_requires_contemporaneous_trigger_evidence(self) -> None:
        evidence = self.packet()['evidence']
        assert isinstance(evidence, list)
        evidence.append({
            'scope_type': 'symbol', 'scope_id': '601567', 'signal_type': 'risk_exit_gate',
            'payload': {'status': 'triggered'}, 'verification_status': 'verified',
            'as_of_date': '2026-08-09', 'source': 'fixture',
        })
        result = freeze_decision_packet(
            self.conn, self.write_packet(self.packet(evidence=evidence, orders=[self.buy_order(
                action='exit', trade_type='risk_exit', target_weight=None, max_weight=None,
                risk_budget_r=None, stress_stop_price=None, max_open_gap_pct=None,
                logic_invalidation='risk threshold breached', reason_codes=['risk_limit_breached'],
                evidence_indexes=[2],
            )])), '2026-08-11T08:00:00+08:00'
        )

        self.assertEqual('unverified', result.orders[0].permission)
        self.assertIn('unverified_risk_exit_evidence', result.orders[0].reason_codes)

    def test_active_slot_primary_key_rejects_duplicate_ready_track(self) -> None:
        first = freeze_decision_packet(
            self.conn, self.write_packet(self.packet()), '2026-08-11T08:00:00+08:00'
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO decision_active_slots(as_of_date, track, batch_id) VALUES(?, ?, ?)",
                ('2026-08-10', 'shadow', first.batch_id),
            )

    def test_context_is_point_in_time_private_and_hashes_normalized_data(self) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO decision_snapshots(snapshot_id, as_of_date, available_at, scope_type, scope_id, signal_type, "
                "payload_json, verification_status, source) VALUES("
                "'evidence-current', '2026-08-10', '2026-08-10T09:00:00+08:00', 'symbol', '601567', 'classification_gate', "
                "'{\"status\":\"verified\",\"note\":\"private prose\",\"nested\":{\"broker\":\"secret\"}}', 'verified', 'fixture')"
            )
            self.conn.execute(
                "INSERT INTO decision_snapshots(snapshot_id, as_of_date, available_at, scope_type, scope_id, signal_type, "
                "payload_json, verification_status, source) VALUES("
                "'evidence-future', '2026-08-12', '2026-08-12T09:00:00+08:00', 'symbol', '601567', 'classification_gate', "
                "'{\"status\":\"future\"}', 'verified', 'future')"
            )
            self.conn.execute(
                "INSERT INTO decision_snapshots(snapshot_id, as_of_date, available_at, scope_type, scope_id, signal_type, "
                "payload_json, verification_status, source) VALUES("
                "'evidence-newer-red', '2026-08-10', '2026-08-10T10:00:00+08:00', 'symbol', '601567', 'classification_gate', "
                "'{\"status\":\"red\"}', 'unverified', 'newer-private-source')"
            )

        first = prepare_decision_context(
            self.conn, 'universe_fixture', '2026-08-10', '2026-08-10T15:30:00+08:00',
            '2026-08-11', 'rule_fixture'
        )
        second = prepare_decision_context(
            self.conn, 'universe_fixture', '2026-08-10', '2026-08-10T15:30:00+08:00',
            '2026-08-11', 'rule_fixture'
        )
        encoded = json.dumps(first, sort_keys=True)

        self.assertEqual('universe_fixture', first['universe_snapshot_id'])
        self.assertEqual('rule_fixture', first['rule_id'])
        self.assertEqual('universe-hash', first['universe_sha256'])
        self.assertEqual(first['context_sha256'], second['context_sha256'])
        self.assertEqual('14.10', first['prices']['601567']['close'])
        self.assertEqual(hashlib.sha256(b'core').hexdigest(), first['classifications']['601567']['framework_bucket_sha256'])
        self.assertNotIn('snapshot_id', first['evidence'][0])
        self.assertIn('snapshot_sha256', first['evidence'][0])
        self.assertNotIn('evidence-newer-red', encoded)
        self.assertNotIn('evidence-future', encoded)
        self.assertNotIn('"a1"', encoded)
        self.assertNotIn('broker', encoded)
        self.assertNotIn('"source":', encoded)
        self.assertNotIn('private prose', encoded)
        self.assertNotIn('secret', encoded)
        self.assertIn('privacy_sentinels', first)
        self.assertIn('source_sha256', first['evidence'][0])
        self.assertEqual({'601567', '000682'}, set(first['missing_evidence']))
        self.assertIn('account_gate', first['missing_evidence']['000682'])

    def assert_temporal_rejection(self, packet, reason, received="2026-08-11T08:00:00+08:00"):
        with self.assertRaisesRegex(ValueError, reason):
            prepare_decision_context(
                self.conn, packet["universe_snapshot_id"], packet["as_of_date"], packet["cutoff_ts"],
                packet["next_session_date"], packet["rule_id"],
            )
        with self.assertRaisesRegex(ValueError, reason):
            freeze_decision_packet(self.conn, self.write_packet(packet), received)
        for table in ("decision_batches", "decision_active_slots", "decision_snapshots"):
            self.assertEqual(0, self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])

    def test_rejects_universe_unavailable_at_cutoff_in_context_and_freeze(self):
        for field, value in (
            ("holdings_as_of", "2026-08-11"),
            ("week_start", "2026-08-17"),
            ("cutoff_ts", "2026-08-10T07:30:00.000001Z"),
            ("created_at", "2026-08-10T07:30:00.000001Z"),
        ):
            with self.subTest(field=field):
                original = self.conn.execute(f"SELECT {field} FROM universe_snapshots").fetchone()[0]
                self.conn.execute(f"UPDATE universe_snapshots SET {field}=?", (value,))
                self.conn.commit()
                try:
                    self.assert_temporal_rejection(self.packet(), "universe")
                finally:
                    self.conn.execute(f"UPDATE universe_snapshots SET {field}=?", (original,))
                    self.conn.commit()

    def test_rule_registered_after_cutoff_rejected_in_context_and_freeze(self):
        with self.conn:
            self.conn.execute("UPDATE rule_versions SET created_at='2026-08-10T07:30:00.000001Z'")
        self.assert_temporal_rejection(self.packet(), "rule")

    def test_new_freeze_honours_active_risk_rule_at_evidence_cutoff(self):
        with self.conn:
            self.conn.execute("INSERT INTO rule_versions VALUES ('other', '{}', 'other-hash', '2026-08-01T00:00:00Z')")
            self.conn.execute("INSERT INTO active_rules(scope, rule_id, activated_at, activated_by) "
                              "VALUES ('risk', 'other', '2026-08-09T16:00:00Z', 'fixture')")
        self.assert_temporal_rejection(self.packet(), "rule")

    def test_cli_backdated_receipt_cannot_make_late_packet_ready(self):
        from investment_ledger.cli import main
        path = self.write_packet(self.packet())
        out = StringIO()
        with patch("investment_ledger.app.ports.SystemClock.now", return_value=datetime.fromisoformat("2026-08-11T02:00:00Z")), redirect_stdout(out):
            code = main(["freeze-decisions", "--db", str(self.root / "ledger.sqlite3"), "--file", str(path),
                         "--received-at", "2026-08-11T08:00:00+08:00"])
        self.assertEqual(0, code)
        result = json.loads(out.getvalue())
        self.assertEqual("late", result["status"])
        self.assertEqual(0, self.conn.execute("SELECT COUNT(*) FROM decision_active_slots").fetchone()[0])
        detail = self.conn.execute("SELECT detail_json FROM audit_log WHERE action='decision.freeze'").fetchone()
        self.assertEqual("2026-08-11T08:00:00+08:00", json.loads(detail[0])["client_prepared_at"])

    def test_packet_cannot_extend_execution_cutoff_to_evening_or_next_day(self):
        for claimed in ("2026-08-11T22:00:00+08:00", "2026-08-12T09:15:00+08:00"):
            with self.subTest(claimed=claimed), self.assertRaisesRegex(ValueError, "execution_cutoff_ts"):
                freeze_decision_packet(self.conn, self.write_packet(self.packet(execution_cutoff_ts=claimed)),
                                       "2026-08-11T19:00:00+08:00")
        self.assertEqual(0, self.conn.execute("SELECT COUNT(*) FROM decision_active_slots").fetchone()[0])

    def test_rejects_skipped_next_session_and_unverifiable_calendar(self):
        with self.conn:
            self.conn.execute("INSERT INTO exchange_calendar(exchange,trade_date,is_open,source,verification_status) "
                              "VALUES ('SSE','2026-08-12',1,'fixture','verified')")
        delayed = self.packet(next_session_date="2026-08-12", execution_cutoff_ts="2026-08-12T09:15:00+08:00",
                              orders=[self.buy_order(valid_from="2026-08-12", valid_until="2026-08-12")])
        self.assert_temporal_rejection(delayed, "next_session_date")
        with self.conn:
            self.conn.execute("DELETE FROM exchange_calendar WHERE trade_date='2026-08-11'")
        with self.assertRaisesRegex(ValueError, "calendar"):
            freeze_decision_packet(self.conn, self.write_packet(delayed), "2026-08-12T08:00:00+08:00")
        with self.conn:
            self.conn.execute("INSERT INTO exchange_calendar(exchange,trade_date,is_open,source,verification_status) "
                              "VALUES ('SSE','2026-08-11',0,'fixture','unverified')")
        with self.assertRaisesRegex(ValueError, "calendar"):
            freeze_decision_packet(self.conn, self.write_packet(delayed), "2026-08-12T08:00:00+08:00")
        with self.conn:
            self.conn.execute("UPDATE exchange_calendar SET verification_status='verified'")
        holiday = freeze_decision_packet(self.conn, self.write_packet(delayed), "2026-08-12T01:15:00Z")
        self.assertEqual("ready", holiday.status)

    def test_retry_uses_frozen_calendar_without_reclassifying_old_decision(self):
        path = self.write_packet(self.packet())
        original = freeze_decision_packet(self.conn, path, "2026-08-11T01:15:00Z")
        with self.conn:
            self.conn.execute("UPDATE exchange_calendar SET is_open=0")
        retry = freeze_decision_packet(self.conn, path, "2026-08-13T01:15:00Z")
        self.assertTrue(retry.duplicate)
        self.assertEqual(original.batch_id, retry.batch_id)
        self.assertEqual("ready", retry.status)
        generation = json.loads(self.conn.execute("SELECT generation_json FROM decision_batches").fetchone()[0])
        self.assertEqual("sse-next-session-0915-v1", generation["deadline_rule"])
        self.assertEqual(64, len(generation["calendar_sha256"]))

    def test_missing_calendar_allows_research_context_and_prevents_ready_freeze(self):
        with self.conn:
            self.conn.execute("DELETE FROM exchange_calendar")
        ctx = prepare_decision_context(self.conn, "universe_fixture", "2026-08-10", "2026-08-10T15:30:00+08:00",
                                       "2026-08-11", "rule_fixture")
        self.assertEqual("calendar_unverified", ctx["calendar_status"])
        self.assertIsNone(ctx["execution_cutoff_ts"])
        with self.assertRaisesRegex(ValueError, "calendar_unverified"):
            freeze_decision_packet(self.conn, self.write_packet(self.packet()), "2026-08-11T01:15:00Z")
        self.assertEqual(0, self.conn.execute("SELECT COUNT(*) FROM decision_active_slots").fetchone()[0])

    def test_intraday_context_excludes_same_day_close_and_end_of_day_snapshot(self):
        with self.conn:
            self.conn.execute("UPDATE universe_snapshots SET cutoff_ts='2026-08-09T12:00:00Z', "
                              "created_at='2026-08-09T13:00:00Z'")
            self.conn.execute("INSERT INTO market_prices(symbol, trade_date, high, low, close, source, ingested_at) "
                              "VALUES ('601567', '2026-08-10', '88', '88', '88', 'fixture', '2026-08-10T07:01:00Z')")
            self.conn.execute("INSERT INTO account_snapshots(account_id, as_of_date, cash, source_batch_id) "
                              "VALUES ('a1','2026-08-10','99999','fixture-batch')")
        def context(at):
            return prepare_decision_context(self.conn, "universe_fixture", "2026-08-10", at,
                                            "2026-08-11", "rule_fixture")
        early = context("2026-08-10T14:59:59+08:00")
        self.assertEqual("2026-08-08", early["prices"]["601567"]["trade_date"])
        self.assertEqual("2026-08-08", early["current_portfolio"]["as_of_date"])
        with self.conn:
            self.conn.execute("UPDATE market_prices SET close='77' WHERE trade_date='2026-08-10'")
            self.conn.execute("UPDATE account_snapshots SET cash='88888' WHERE as_of_date='2026-08-10'")
        self.assertEqual(early["context_sha256"], context("2026-08-10T14:59:59+08:00")["context_sha256"])
        after = context("2026-08-10T15:30:00+08:00")
        self.assertEqual("77", after["prices"]["601567"]["close"])
        self.assertEqual("2026-08-10", after["current_portfolio"]["as_of_date"])

    def test_retroactive_inputs_arriving_later_do_not_change_old_context(self):
        def context(at):
            return prepare_decision_context(self.conn, "universe_fixture", "2026-08-10", at,
                                            "2026-08-11", "rule_fixture")
        cutoff = "2026-08-10T15:30:00+08:00"
        before = context(cutoff)
        with self.conn:
            self.conn.execute("INSERT INTO import_batches(batch_id,account_id,broker,source_path,file_sha256,imported_at,status) "
                              "VALUES ('late','a1','fixture','late.csv','late','2026-08-10T07:30:00.000001Z','success')")
            self.conn.execute("INSERT INTO account_snapshots(account_id,as_of_date,cash,source_batch_id) "
                              "VALUES ('a1','2026-08-09','123456','late')")
            self.conn.execute("INSERT INTO account_snapshot_positions(account_id,as_of_date,symbol,name,quantity,verification_status,source_batch_id) "
                              "VALUES ('a1','2026-08-08','000682','fixture','999','verified','late')")
            self.conn.execute("INSERT INTO market_prices(symbol,trade_date,high,low,close,source,ingested_at) "
                              "VALUES ('601567','2026-08-09','88','88','88','fixture','2026-08-10T07:30:00.000001Z')")
            self.conn.execute("INSERT INTO instrument_classifications(classification_id,symbol,valid_from,industry,verification_status,source,known_at) "
                              "VALUES ('retro','601567','2026-08-09','new industry','verified','fixture','2026-08-10T07:30:00.000001Z')")
        older = context(cutoff)
        self.assertEqual(before["prices"], older["prices"])
        self.assertEqual(before["classifications"], older["classifications"])
        self.assertEqual(before["opening_portfolio"], older["opening_portfolio"])
        self.assertEqual(before["current_portfolio"], older["current_portfolio"])
        self.assertEqual(before["context_sha256"], older["context_sha256"])
        newer = context("2026-08-10T15:30:00.000001+08:00")
        self.assertEqual("88", newer["prices"]["601567"]["close"])
        self.assertEqual("2026-08-09", newer["classifications"]["601567"]["valid_from"])
        self.assertEqual("123456", newer["current_portfolio"]["summary"]["cash"])

    def test_undated_inputs_cannot_become_original_decision_evidence(self):
        with self.conn:
            self.conn.execute("UPDATE market_prices SET ingested_at=NULL")
            self.conn.execute("UPDATE instrument_classifications SET known_at=NULL")
            self.conn.execute("UPDATE account_snapshots SET source_batch_id=NULL")
        ctx = prepare_decision_context(self.conn, "universe_fixture", "2026-08-10", "2026-08-10T15:30:00+08:00",
                                       "2026-08-11", "rule_fixture")
        self.assertFalse(ctx["prices"])
        self.assertFalse(ctx["classifications"])
        self.assertIsNone(ctx["opening_portfolio"]["as_of_date"])
        self.assertIsNone(ctx["current_portfolio"]["as_of_date"])
        self.assertIn("price_known_by_cutoff", ctx["missing_evidence"]["601567"])
        self.assertIn("classification_known_by_cutoff", ctx["missing_evidence"]["601567"])
        self.assertIn("snapshot_known_by_cutoff", ctx["missing_evidence"]["601567"])

    def test_new_import_receipts_preserve_subsecond_cutoff_boundary(self):
        from investment_ledger import holdings, prices, universe
        instant = datetime.fromisoformat("2026-08-10T07:30:00.000001+00:00")
        for module in (holdings, prices, universe):
            with self.subTest(module=module.__name__), patch.object(module, "datetime", wraps=datetime) as clock:
                clock.now.return_value = instant
                self.assertEqual(instant.isoformat(), module._utc_now())

    def test_freeze_cannot_claim_knowledge_later_than_actual_receipt(self):
        with self.assertRaisesRegex(ValueError, "received_at"):
            freeze_decision_packet(self.conn, self.write_packet(self.packet()), "2026-08-10T07:29:59.999999Z")
        self.assertEqual(0, self.conn.execute("SELECT COUNT(*) FROM decision_active_slots").fetchone()[0])

    def test_context_cutoff_uses_shanghai_date_and_excludes_later_same_day_evidence(self) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO decision_snapshots(snapshot_id, as_of_date, available_at, scope_type, scope_id, signal_type, "
                "payload_json, verification_status, source) VALUES("
                "'after-cutoff', '2026-08-10', '2026-08-10T16:00:00+08:00', 'symbol', '601567', 'classification_gate', "
                "'{\"status\":\"red\"}', 'unverified', 'fixture')"
            )
        context = prepare_decision_context(
            self.conn, 'universe_fixture', '2026-08-10', '2026-08-10T15:30:00+08:00',
            '2026-08-11', 'rule_fixture'
        )
        self.assertNotIn('after-cutoff', json.dumps(context, sort_keys=True))
        with self.assertRaisesRegex(ValueError, 'Asia/Shanghai'):
            prepare_decision_context(
                self.conn, 'universe_fixture', '2026-08-10', '2026-08-11T00:30:00+08:00',
                '2026-08-11', 'rule_fixture'
            )

    def test_context_excludes_future_declared_date_and_canonicalizes_equivalent_cutoffs(self) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO decision_snapshots(snapshot_id, as_of_date, available_at, scope_type, scope_id, signal_type, "
                "payload_json, verification_status, source) VALUES("
                "'early-future-declared', '2026-08-11', '2026-08-10T09:00:00+08:00', 'symbol', '601567', "
                "'classification_gate', '{\"status\":\"red\"}', 'unverified', 'fixture')"
            )
        shanghai = prepare_decision_context(
            self.conn, 'universe_fixture', '2026-08-10', '2026-08-10T15:30:00+08:00',
            '2026-08-11', 'rule_fixture'
        )
        utc = prepare_decision_context(
            self.conn, 'universe_fixture', '2026-08-10', '2026-08-10T07:30:00+00:00',
            '2026-08-11', 'rule_fixture'
        )
        self.assertNotIn('early-future-declared', json.dumps(shanghai, sort_keys=True))
        self.assertEqual('2026-08-10T15:30:00+08:00', utc['cutoff_ts'])
        self.assertEqual(shanghai['context_sha256'], utc['context_sha256'])

    def test_context_preserves_subseconds_and_hashes_equivalent_instants_equally(self) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO decision_snapshots(snapshot_id, as_of_date, available_at, scope_type, scope_id, signal_type, "
                "payload_json, verification_status, source) VALUES(" 
                "'subsecond-evidence', '2026-08-10', '2026-08-10T09:00:00.500+08:00', 'account', 'a1', 'account_gate', "
                "'{\"status\":\"green\"}', 'verified', 'fixture')"
            )

        shanghai = prepare_decision_context(
            self.conn, 'universe_fixture', '2026-08-10', '2026-08-10T15:30:00.500+08:00',
            '2026-08-11', 'rule_fixture'
        )
        utc = prepare_decision_context(
            self.conn, 'universe_fixture', '2026-08-10', '2026-08-10T07:30:00.500+00:00',
            '2026-08-11', 'rule_fixture'
        )

        account = next(item for item in shanghai['evidence'] if item['scope_type'] == 'account')
        self.assertEqual('2026-08-10T09:00:00.500000+08:00', account['available_at'])
        self.assertEqual('2026-08-10T15:30:00.500000+08:00', shanghai['cutoff_ts'])
        self.assertEqual(shanghai['context_sha256'], utc['context_sha256'])

    def test_context_canonicalizes_stored_evidence_availability_to_shanghai(self) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO decision_snapshots(snapshot_id, as_of_date, available_at, scope_type, scope_id, signal_type, "
                "payload_json, verification_status, source) VALUES("
                "'utc-evidence', '2026-08-10', '2026-08-10T01:00:00+00:00', 'account', 'a1', 'account_gate', "
                "'{\"status\":\"green\"}', 'verified', 'fixture')"
            )

        context = prepare_decision_context(
            self.conn, 'universe_fixture', '2026-08-10', '2026-08-10T15:30:00+08:00',
            '2026-08-11', 'rule_fixture'
        )

        account = next(item for item in context['evidence'] if item['scope_type'] == 'account')
        self.assertEqual('2026-08-10T09:00:00+08:00', account['available_at'])

    def test_packet_cutoff_must_have_the_as_of_shanghai_date(self) -> None:
        payload = self.packet(cutoff_ts='2026-08-09T15:30:00+08:00')
        with self.assertRaisesRegex(ValueError, 'Asia/Shanghai'):
            freeze_decision_packet(self.conn, self.write_packet(payload), '2026-08-11T08:00:00+08:00')

    def test_equal_timestamp_contradictory_gate_is_exported_fail_closed(self) -> None:
        with self.conn:
            self.conn.executemany(
                "INSERT INTO decision_snapshots(snapshot_id, as_of_date, available_at, scope_type, scope_id, signal_type, "
                "payload_json, verification_status, source) VALUES(?, '2026-08-10', '2026-08-10T09:00:00+08:00', "
                "'account', 'a1', 'account_gate', ?, 'verified', 'fixture')",
                [('account-green', '{"status":"green"}'), ('account-red', '{"status":"red"}')],
            )
        context = prepare_decision_context(
            self.conn, 'universe_fixture', '2026-08-10', '2026-08-10T15:30:00+08:00',
            '2026-08-11', 'rule_fixture'
        )
        account = next(item for item in context['evidence'] if item['scope_type'] == 'account')
        self.assertEqual('unverified', account['verification_status'])
        self.assertEqual('conflict', account['payload']['status'])
        self.assertIn('account_gate', context['missing_evidence']['601567'])

    def test_context_projects_rules_universe_and_classifications_without_prose(self) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE rule_versions SET rules_json = ? WHERE rule_id = 'rule_fixture'",
                ('{"version":1,"single_stock_active_limit":"0.08","note":"recommend buy private account a1"}',),
            )
            self.conn.execute(
                "UPDATE universe_members SET name = 'recommend buy\nprivate account a1', "
                "exclusion_reason = 'private account note' WHERE symbol = '000682'"
            )
            self.conn.execute(
                "UPDATE instrument_classifications SET industry = 'recommend buy private account a1', "
                "framework_bucket = 'core\nprose' WHERE classification_id = 'class-current'"
            )
        context = prepare_decision_context(
            self.conn, 'universe_fixture', '2026-08-10', '2026-08-10T15:30:00+08:00',
            '2026-08-11', 'rule_fixture'
        )
        encoded = json.dumps(context, sort_keys=True)
        for forbidden in ('recommend', 'private account', '"a1"', 'note', '\\n'):
            self.assertNotIn(forbidden, encoded)
        self.assertEqual({'version', 'single_stock_active_limit'}, set(context['rules']))
        member = next(item for item in context['universe_members'] if item['symbol'] == '000682')
        self.assertNotIn('name', member)
        self.assertEqual('watch', member['stage'])
        self.assertNotIn('industry', context['classifications']['601567'])
        self.assertIn('privacy_sentinels', context)

    def test_context_exports_symbols_only_and_hashes_classification_labels(self) -> None:
        chinese_name = '机密证券名称不要输出'
        english_name = 'SECRET_POSITION_NAME_MUST_NOT_LEAK'
        chinese_label = '分类标签中文任意描述不得输出'
        english_label = 'SECRET_CLASSIFICATION_PROSE_MUST_NOT_LEAK'
        with self.conn:
            self.conn.execute(
                "UPDATE universe_members SET name = ? WHERE snapshot_id = 'universe_fixture' AND symbol = '000682'",
                (chinese_name,),
            )
            self.conn.execute(
                "UPDATE account_snapshot_positions SET name = ? WHERE account_id = 'a1' AND as_of_date = '2026-08-08'",
                (english_name,),
            )
            self.conn.execute(
                "UPDATE instrument_classifications SET stock_type = ?, framework_bucket = ?, industry = ? "
                "WHERE classification_id = 'class-current'",
                (chinese_label, english_label, 'industry-category'),
            )

        context = prepare_decision_context(
            self.conn, 'universe_fixture', '2026-08-10', '2026-08-10T15:30:00+08:00',
            '2026-08-11', 'rule_fixture'
        )
        encoded = json.dumps(context, ensure_ascii=False, sort_keys=True)
        classification = context['classifications']['601567']
        positions = context['opening_portfolio']['positions']

        for forbidden in (chinese_name, english_name, chinese_label, english_label, 'industry-category'):
            self.assertNotIn(forbidden, encoded)
        self.assertTrue(all('name' not in member for member in context['universe_members']))
        self.assertTrue(all('name' not in position for position in positions))
        self.assertNotIn('framework_bucket', classification)
        self.assertNotIn('stock_type', classification)
        self.assertEqual(hashlib.sha256(chinese_label.encode('utf-8')).hexdigest(), classification['stock_type_sha256'])
        self.assertEqual(hashlib.sha256(english_label.encode('utf-8')).hexdigest(), classification['framework_bucket_sha256'])
        self.assertEqual(hashlib.sha256(b'industry-category').hexdigest(), classification['industry_sha256'])
        self.assertEqual({'valid_from', 'valid_to', 'verification_status', 'source_sha256',
                          'stock_type_sha256', 'framework_bucket_sha256', 'industry_sha256'}, set(classification))


if __name__ == '__main__':
    unittest.main()
