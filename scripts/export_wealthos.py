"""Export one local WealthOS M2 space for the offline reader. No database access."""

import argparse
from datetime import date
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from urllib.parse import urlencode
from uuid import UUID


LIMIT = 8 * 1024 * 1024
CONTRACT = 'wealthos.ledger.v1'


class ExportError(ValueError):
    pass


def require(condition, message='Inconsistent WealthOS response. Export stopped.'):
    if not condition:
        raise ExportError(message)


def fen(value):
    require(isinstance(value, str) and re.fullmatch(r'0|-?[1-9][0-9]{0,27}', value))
    return int(value)


def local_reader(port, path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as source:
        info = os.fstat(source.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
                'Use a private, owner-only token file.')
        token = source.read(128).strip()
        require(info.st_size < 128 and re.fullmatch(rb'[A-Za-z0-9_-]{43}', token),
                'Invalid token file.')

    # A numeric loopback address, no environment proxy, redirects or request logging.
    def read(resource, **params):
        connection = HTTPConnection('127.0.0.1', port, timeout=12)
        try:
            target = '/api/v1/spaces' + resource
            if params:
                target += '?' + urlencode(params)
            connection.request('GET', target, headers={'Authorization': b'Bearer ' + token})
            response = connection.getresponse()
            require(response.status != 409, 'Ledger changed. Start the export again.')
            require(response.status == 200, f'WealthOS returned HTTP {response.status}.')
            data = response.read(LIMIT + 1)
            require(len(data) <= LIMIT, 'Response exceeds 8 MiB.')
            return json.loads(data)
        finally:
            connection.close()

    return read


def snapshot(read, space_id=None, period=None):
    spaces = [s for s in read('') if space_id is None or s['id'] == str(space_id)]
    require(len(spaces) == 1, 'Select one accessible space with --space UUID.')
    space = {k: spaces[0][k] for k in ('id', 'kind', 'name')}
    base = '/' + str(UUID(space['id']))
    report = read(base + '/report', **(period or {}))
    pin = {key: report[key] for key in ('from', 'to', 'version')}
    require(not period or all(pin[k] == v for k, v in period.items()))
    require(re.fullmatch(r'[0-9]+', pin['version']))
    evidence = {}
    size = 0

    def collect(key, expected, **params):
        nonlocal size
        offset = total = 0
        while True:
            page = read(base + '/evidence', **pin, **params, offset=offset)
            require(type(page['hasMore']) is bool and (page['items'] or not page['hasMore']))
            for row in page['items']:
                event = evidence.setdefault(row['eventId'], {
                    'bookedOn': row['bookedOn'], 'label': row['label'], 'accounts': {}, 'metrics': {}})
                require(row['bookedOn'] == event['bookedOn'] and row['label'] == event['label'])
                group = event['accounts' if 'accountId' in params else 'metrics']
                require(key not in group)
                group[key] = row['amountFen']
                total += fen(row['amountFen'])
                size += len(key) + len(row['amountFen'])
                require(size <= LIMIT, 'Evidence exceeds 8 MiB.')
            if not page['hasMore']:
                break
            offset += len(page['items'])
        require(expected is None or total == fen(expected))

    for account in report['accounts']:
        collect(account['id'], account.get('signedFen'), metric='account', accountId=account['id'])
    for metric in report['metrics']:
        collect(metric['metric'], metric.get('amountFen'), metric=metric['metric'])

    events = []
    size = 0
    for event_id, proof in evidence.items():
        event = read(base + '/events', eventId=event_id, version=pin['version'])
        require(event['id'] == event_id and event['bookedOn'] == proof['bookedOn']
                and event['label'] == proof['label'])
        net = {}
        for posting in event['postings']:
            key = posting['accountId']
            net[key] = net.get(key, 0) + fen(posting['amountFen'])
        require(sum(net.values()) == 0 and {k: str(v) for k, v in net.items() if v} == proof['accounts'])
        event['metrics'] = proof['metrics']
        size += len(json.dumps(event, ensure_ascii=False).encode())
        require(size <= LIMIT, 'Ledger exceeds 8 MiB.')
        events.append(event)
    events.sort(key=lambda e: (e['bookedOn'], e['id']), reverse=True)
    return {'contract': CONTRACT, 'space': space, 'report': report, 'events': events}


def save(document, path):
    data = json.dumps(document, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
    require(len(data) <= LIMIT, 'Ledger exceeds 8 MiB.')
    require(path.name.endswith('.mobile.json'), 'Use a new *.mobile.json file outside the repository.')
    parent = path.parent.resolve(strict=True)
    info = parent.stat()
    require(info.st_uid == os.getuid() and not info.st_mode & 0o077
            and not any((p / '.git').exists() for p in (parent, *parent.parents)),
            'Choose a private, owner-only directory outside Git.')
    with tempfile.NamedTemporaryFile(dir=parent) as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
        os.link(out.name, parent / path.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--token-file', type=Path, required=True)
    parser.add_argument('--space', type=UUID)
    parser.add_argument('--from', dest='start', type=date.fromisoformat)
    parser.add_argument('--to', dest='end', type=date.fromisoformat)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or bool(args.start) != bool(args.end) or (args.start and args.start > args.end):
        parser.error('Use a valid local port and either both dates in order or neither date.')
    period = {'from': args.start.isoformat(), 'to': args.end.isoformat()} if args.start else None
    try:
        save(snapshot(local_reader(args.port, args.token_file), args.space, period), args.output)
    except json.JSONDecodeError:
        parser.error('Invalid JSON from WealthOS.')
    except ExportError as error:
        parser.error(str(error))
    except (HTTPException, OSError, TypeError, ValueError, KeyError, AttributeError):
        parser.error('Check local service, M2 contract, input permissions and unused output path.')
    print('Saved one private offline ledger. Keep this file out of version control.')


if __name__ == '__main__':
    main()
