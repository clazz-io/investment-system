"""Single-use, loopback-only synthetic server for native reader and simulator tests."""
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from threading import Thread
import time
from urllib.parse import parse_qs, urlsplit
import uuid


def spend(ledger):
    data = deepcopy(ledger)
    data['report']['version'] = '23'
    impacts = {'net_worth': -1250, 'liquid_assets': -1250, 'consumption': 1250,
               'liquid_change_excluding_opening': -1250, 'surplus': -1250}
    for total in data['report']['metrics']:
        total['amountFen'] = str(int(total['amountFen']) + impacts.get(total['metric'], 0))
    for account in data['report']['accounts']:
        delta = {'bank': -1250, 'dining': 1250}.get(account['id'], 0)
        account['signedFen'] = str(int(account['signedFen']) + delta)
    data['events'].insert(0, dict(
        id=str(uuid.uuid4()), bookedOn='2026-01-13', sourceRef='synthetic/phone-check', label='合成早餐',
        kind='JOURNAL', reversesId=None, reversedBy=None, metrics={k: str(n) for k, n in impacts.items()},
        postings=[dict(accountId='dining', amountFen='1250'), dict(accountId='bank', amountFen='-1250')]))
    return data


def wealth(ledger, *, revision=None):
    version = ledger['report']['version']
    net = next(m['amountFen'] for m in ledger['report']['metrics'] if m['metric'] == 'net_worth')
    data = dict(contract='wealthos.wealth.v1', version=version, ledger=ledger, investment=None,
                manifest=dict(ledger=version, investment='', snapshot='', research='', fx=''),
                assetsFen=net, debtFen='0', netFen=net, bookCoveredFen='0', coverage=[],
                gaps=[], history=[], plan=None, demo=True)
    if revision is None:
        return data
    rate = '0.92' if revision == 1 else '0.96'
    amount = '230000' if revision == 1 else '240000'
    stamp = '2026-01-13T08:00:00Z'
    revision = str(revision)
    data['version'] = str(30 + int(revision))
    data['manifest'].update(investment=revision, snapshot='close', research='7', fx=revision)
    data['coverage'] = [dict(id='broker', asset='brokerage', debt=None, transit=False)]
    data['bookCoveredFen'] = '200000'
    data['netFen'] = data['assetsFen'] = str(int(net) - 200000 + int(amount))
    holding = dict(securityId='HKEX:00700', issuerId='company', name='合成公司', exchange='HKEX',
                   symbol='00700', shareClass='ORDINARY', currency='HKD', quantity='2.5', price='1000',
                   costMinor='247500', marketMinor='250000', marketFen=amount, valuedAt=stamp,
                   review='需复核', valuation='模型不适用', evidence='synthetic')
    data['investment'] = dict(contract='wealthos.investment.v2', producer='fixture', scope='family',
        snapshotId='close', revision=revision, researchVersion='7', fxVersion=revision,
        asOf=stamp, knownAt=stamp, statementDate=stamp[:10], evidence='synthetic', status='verified',
        gaps=[], fx=[{'from': 'HKD', 'to': 'CNY', 'rate': rate, 'at': stamp,
                      'source': 'fixture', 'version': revision}],
        accounts=[dict(id='broker', name='合成账户', cash=[], positions=[holding],
                       assetsFen=amount, netFen=amount, debtFen='0', flowFen='0', gaps=[])])
    return data


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, code, result=None):
        body = json.dumps(result, ensure_ascii=False).encode() if result is not None else b''
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self):
        url = urlsplit(self.path)
        if self.headers.get('Authorization') != 'Bearer ' + self.server.token:
            return self.respond(401)
        if url.path == '/api/v1/spaces':
            return self.respond(200, [self.server.original['space']])
        base = '/api/v1/spaces/' + self.server.original['space']['id']
        if url.path == base + '/insights':
            return self.respond(200, dict(topic='spending', version='32', asOf='2026-01-31',
                                          configured=False, model='', answer='离线测试', evidence=['book'], gaps=[]))
        if url.path != base + '/wealth-sync':
            return self.respond(404)
        query = parse_qs(url.query)
        after = query.get('after', [None])[0]
        if after is None:
            return self.respond(200, wealth(self.server.original))
        if after == '22':
            if self.server.fail_once:
                self.server.fail_once = False
                return self.respond(503)
            return self.respond(200, wealth(self.server.updated))
        if after == '23':
            if query.get('waitSeconds') == ['15']:
                time.sleep(2)
            return self.respond(204)
        # Deliberately wrong replies to exercise fail-closed behavior.
        if after == '24':
            return self.respond(200, wealth(self.server.updated))
        if after == '25':
            altered = deepcopy(self.server.updated)
            altered['space']['id'] = str(uuid.uuid4())
            return self.respond(200, wealth(altered))
        if after == '26':
            self.send_response(302)
            self.send_header('Location', '/api/v1/spaces')
            self.end_headers()
            return
        if after == '27':
            return self.respond(413)
        if after == '29':
            return self.respond(429)
        if after in ('30', '31'):
            return self.respond(200, wealth(self.server.original, revision=int(after) - 29))
        if after in ('33', '34', '35'):
            invalid = wealth(deepcopy(self.server.original), revision=2)
            invalid['version'] = '36'
            if after == '33':
                invalid['manifest']['fx'] = '5'
            elif after == '34':
                invalid['netFen'] = '1966000'
            else:
                invalid['ledger']['events'][0]['postings'][0]['amountFen'] = '0.5'
            return self.respond(200, invalid)
        return self.respond(409)

    def do_POST(self):
        if self.headers.get('Authorization') != 'Bearer ' + self.server.token:
            return self.respond(401)
        prefix = '/api/v1/spaces/' + self.server.original['space']['id'] + '/'
        if not self.path.startswith(prefix):
            return self.respond(404)
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        route = self.path.removeprefix(prefix)
        if route in ('accounts', 'events', 'reversals', 'openings'):
            key = data.get('sourceRef') or data.get('commandId') or data['id']
            if key in self.server.receipts:
                if data != self.server.receipts[key]:
                    return self.respond(409)
                return self.respond(200, dict(id=key, created=False))
            if route == 'events':
                assert data['kind'] == 'JOURNAL'
                assert data['postings'] == [{'accountId': 'dining', 'amountFen': '1250'},
                                             {'accountId': 'bank', 'amountFen': '-1250'}]
            if route == 'openings':
                assert data['openingFen'] == '-305' and data['version'] == '22'
            self.server.receipts[key] = data
            return self.respond(201, dict(id=key, created=True))
        if route != 'plan':
            return self.respond(404)
        return self.respond(200, {'version': '33'}) if data['budgetFen'] == '12000' else self.respond(403)


def main():
    mode, target, *args = sys.argv[1:]
    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server, tempfile.TemporaryDirectory() as tmp:
        server.token = secrets.token_urlsafe(32)
        server.original = json.loads((Path(__file__).resolve().parents[1] / 'Cockpit/Resources/Ledger.json').read_bytes())
        server.updated = spend(server.original)
        server.receipts = {}
        server.fail_once = mode == 'host'
        if mode == 'host':
            path = Path(tmp) / 'synthetic-sync-input'
            command = [target, '--sync', str(path)]
        elif mode == 'simulator':
            data = subprocess.check_output(['xcrun', 'simctl', 'get_app_container', target,
                                            'io.clazz.InvestmentCockpit', 'data'], text=True).strip()
            path = Path(data) / 'Library/Caches/synthetic-sync-input'
            path.parent.mkdir(parents=True, exist_ok=True)
            command = args
        else:
            raise ValueError('Expected host or simulator')
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w') as file:
            file.write(str(server.server_port) + '\n' + server.token)
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            return subprocess.call(command)
        finally:
            server.shutdown()
            path.unlink(missing_ok=True)


if __name__ == '__main__':
    sys.exit(main())
