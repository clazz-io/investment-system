import copy
import json
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID

from scripts.export_wealthos import local_reader, save, snapshot


FIXTURE = Path(__file__).resolve().parents[1] / 'ios/Cockpit/Resources/Ledger.json'


class WealthExportTest(unittest.TestCase):
    def setUp(self):
        self.doc = json.loads(FIXTURE.read_bytes())
        self.prefix = '/' + self.doc['space']['id']
        self.pages = 0

    def read(self, path, **params):
        if not path:
            return [self.doc['space']]
        report = self.doc['report']
        if path == self.prefix + '/report':
            return report
        self.assertEqual(params['version'], report['version'])
        if path == self.prefix + '/events':
            event = next(e for e in self.doc['events'] if e['id'] == params['eventId'])
            return {k: v for k, v in event.items() if k != 'metrics'}
        self.assertEqual(path, self.prefix + '/evidence')
        for key in ('from', 'to'):
            self.assertEqual(params[key], report[key])
        items = []
        for e in self.doc['events']:
            if params['metric'] == 'account':
                amount = sum(int(p['amountFen']) for p in e['postings'] if p['accountId'] == params['accountId'])
            else:
                amount = int(e['metrics'].get(params['metric'], '0'))
            if amount:
                items.append(dict(eventId=e['id'], amountFen=str(amount), label=e['label'], bookedOn=e['bookedOn']))
        offset = params['offset']
        self.pages += bool(offset)
        return dict(items=items[offset:offset+2], hasMore=offset+2 < len(items))

    def test_full_round_trip_pins_all_pages_and_accounts(self):
        self.assertEqual(snapshot(self.read), self.doc)
        self.assertGreater(self.pages, 0)
        self.assertEqual(len(self.doc['events']), 12)
        self.assertEqual(sum(len(e['postings']) for e in self.doc['events']), 25)
        self.assertFalse(any('token' in key.lower() for key in self.doc['space']))

    def test_no_implicit_cross_space_selection(self):
        spaces = [self.doc['space'], {**self.doc['space'], 'id': str(UUID(int=2))}]

        def read(path, **params):
            return spaces if not path else self.read(path, **params)

        with self.assertRaises(ValueError):
            snapshot(read)
        with self.assertRaises(ValueError):
            snapshot(read, UUID(int=3))
        self.assertEqual(snapshot(read, UUID(self.doc['space']['id'])), self.doc)

    def test_inconsistent_evidence_is_rejected(self):
        for failure in ('repeat', 'wrong_event', 'bad_posting', 'bad_total', 'precision'):
            def read(path, **params):
                data = copy.deepcopy(self.read(path, **params))
                if path.endswith('/evidence') and data['items'] and failure == 'repeat':
                    data['items'].append(data['items'][0])
                if path.endswith('/events'):
                    if failure == 'wrong_event':
                        data['id'] = 'another'
                    if failure == 'bad_posting':
                        data['postings'][0]['amountFen'] = '1'
                if path.endswith('/report'):
                    if failure == 'bad_total':
                        data['metrics'][0]['amountFen'] = '1'
                    if failure == 'precision':
                        data['metrics'][0]['amountFen'] = 1686000.0
                return data

            with self.subTest(failure=failure), self.assertRaises(ValueError):
                snapshot(read)

    def test_loopback_no_redirects_stale_version_and_private_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            token = Path(tmp, 'token')
            token.write_text(secrets.token_urlsafe(32))
            token.chmod(0o644)
            with self.assertRaises(ValueError):
                local_reader(12345, token)
            token.chmod(0o600)
            read = local_reader(12345, token)
            for status in (302, 401, 404, 409):
                with patch('scripts.export_wealthos.HTTPConnection') as connect:
                    connect.return_value.getresponse.return_value.status = status
                    with self.assertRaises(ValueError):
                        read('')
                    connect.assert_called_once_with('127.0.0.1', 12345, timeout=12)
                    self.assertEqual(connect.return_value.request.call_count, 1)
                    self.assertEqual(connect.return_value.request.call_args.args[0], 'GET')
            repo = Path(tmp, 'repo')
            repo.mkdir(mode=0o700)
            (repo / '.git').mkdir()
            with self.assertRaises(ValueError):
                save({}, repo / 'data.mobile.json')
            output = Path(tmp, 'private.mobile.json')
            save(self.doc, output)
            self.assertEqual(output.stat().st_mode & 0o777, 0o600)
            self.assertEqual(json.loads(output.read_bytes()), self.doc)
            with self.assertRaises(FileExistsError):
                save({}, output)
            with self.assertRaises(ValueError):
                save({}, Path(tmp, 'renamed.json'))
