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
        if url.path != '/api/v1/spaces/' + self.server.original['space']['id'] + '/ledger-sync':
            return self.respond(404)
        query = parse_qs(url.query)
        after = query.get('after', [None])[0]
        if after is None:
            return self.respond(200, self.server.original)
        if after == '22':
            if self.server.fail_once:
                self.server.fail_once = False
                return self.respond(503)
            return self.respond(200, self.server.updated)
        if after == '23':
            if query.get('waitSeconds') == ['15']:
                time.sleep(2)
            return self.respond(204)
        # Deliberately wrong replies to exercise fail-closed behavior.
        if after == '24':
            return self.respond(200, self.server.updated)
        if after == '25':
            altered = deepcopy(self.server.updated)
            altered['space']['id'] = str(uuid.uuid4())
            return self.respond(200, altered)
        if after == '26':
            self.send_response(302)
            self.send_header('Location', '/api/v1/spaces')
            self.end_headers()
            return
        if after == '27':
            return self.respond(413)
        return self.respond(409)


def main():
    mode, target, *args = sys.argv[1:]
    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server, tempfile.TemporaryDirectory() as tmp:
        server.token = secrets.token_urlsafe(32)
        server.original = json.loads((Path(__file__).resolve().parents[1] / 'Cockpit/Resources/Ledger.json').read_bytes())
        server.updated = spend(server.original)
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
