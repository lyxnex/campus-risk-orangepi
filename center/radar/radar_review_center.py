"""Local radar evidence receiver and review console."""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import math
from pathlib import Path
import re
from secrets import token_hex
import sqlite3
from threading import Thread
from urllib.parse import parse_qs, urlsplit


VERDICTS = ('待复核', '日常活动', '疑似风险', '无法判断')
MAX_BYTES = 512 * 1024
EVENT_ID = re.compile(r'[a-f0-9]{64}')
DEVICE = re.compile(r'[\w.-]{1,64}')
SITE = re.compile(r'site-([1-9][0-9]{0,3})')
FIELDS = {'event_id', 'device_id', 'model', 'observed_utc', 'frame_start', 'frame_end',
          'radhar_score', 'xrf55_score', 'raw_points', 'points'}
VOTE_FIELDS = {'decision', 'radhar_vote', 'xrf55_vote'}
LEGACY = 'legacy_candidate'
HTML = Path(__file__).with_name('radar_review.html')


@dataclass(frozen=True)
class Board:
    ip: str
    site_id: str
    device_ids: tuple
    token: str


def site_name(site_id):
    return '现场采集点'+SITE.fullmatch(site_id)[1] if site_id else '未登记采集点'


def validate(item, board):
    if (not isinstance(item, dict) or set(item)-({'site_id', 'replay_sample'} | VOTE_FIELDS) != FIELDS
            or not isinstance(item['event_id'], str) or not EVENT_ID.fullmatch(item['event_id'])
            or item['device_id'] not in board.device_ids
            or item.get('site_id', board.site_id) != board.site_id
            or not isinstance(item['model'], str) or not re.fullmatch(r'dual-radar-[a-f0-9]{12}', item['model'])):
        raise ValueError('Invalid event identity')
    if 'replay_sample' in item and (not isinstance(item['replay_sample'], str)
                                   or not re.fullmatch(r'[a-zA-Z0-9_.-]{1,64}', item['replay_sample'])
                                   or not VOTE_FIELDS.issubset(item)):
        raise ValueError('Invalid replay metadata')
    if VOTE_FIELDS.intersection(item):
        rad, xrf = item['radhar_vote'], item['xrf55_vote']
        decision = item['decision']
        if (type(rad) is not bool or type(xrf) is not bool or not (rad or xrf)
                or decision != ('agreed_risk' if rad and xrf else 'model_disagreement')):
            raise ValueError('Inconsistent model decision')
    timestamp = datetime.fromisoformat(item['observed_utc'])
    if timestamp.utcoffset() is None or timestamp.utcoffset().total_seconds() != 0:
        raise ValueError('Expected a UTC timestamp')
    for key in ('frame_start', 'frame_end', 'raw_points'):
        if type(item[key]) is not int or not 0 <= item[key] < 2**32:
            raise ValueError('Invalid frame metadata')
    if item['frame_end']-item['frame_start'] != 74:
        raise ValueError('Expected one 75-frame window')
    for key in ('radhar_score', 'xrf55_score'):
        if type(item[key]) not in (int, float) or not 0 <= item[key] <= 1:
            raise ValueError('Invalid score')
    rows = item['points']
    if not isinstance(rows, list) or not 1 <= len(rows) == min(6000, item['raw_points']):
        raise ValueError('Invalid evidence size')
    for row in rows:
        if (not isinstance(row, list) or len(row) != 5
                or any(type(value) not in (int, float) or not math.isfinite(value) for value in row)
                or not 1 <= row[0] <= 75 or row[0] != int(row[0])
                or any(abs(value) > 1e4 for value in row[1:])):
            raise ValueError('Invalid point row')


@contextmanager
def database(path):
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def init_database(db, boards):
    with database(db) as connection:
        connection.execute('PRAGMA journal_mode=WAL')
        connection.execute('BEGIN IMMEDIATE')
        connection.execute('''CREATE TABLE IF NOT EXISTS events (
            id TEXT PRIMARY KEY, device TEXT NOT NULL, observed TEXT NOT NULL, rad REAL NOT NULL,
            xrf REAL NOT NULL, verdict TEXT NOT NULL, received TEXT NOT NULL, reviewed TEXT,
            evidence TEXT NOT NULL, site_id TEXT, decision TEXT)''')
        columns = {row['name'] for row in connection.execute('PRAGMA table_info(events)')}
        if 'site_id' not in columns:
            connection.execute('ALTER TABLE events ADD COLUMN site_id TEXT')
        if 'decision' not in columns:
            connection.execute('ALTER TABLE events ADD COLUMN decision TEXT')
        for board in boards:
            connection.executemany('UPDATE events SET site_id=? WHERE device=? AND site_id IS NULL',
                                   [(board.site_id, device) for device in board.device_ids])


def handler(db, *, boards, web_origin=None):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, code, body, content_type='application/json; charset=utf-8'):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False, allow_nan=False).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'unsafe-inline'; "
                             "style-src 'unsafe-inline'; object-src 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def allowed_host(self):
            return web_origin == 'http://'+self.headers.get('Host', '') if web_origin else True

        def authenticated_board(self):
            authorization = self.headers.get('Authorization', '').encode('utf-8')
            return next((entry for entry in boards if entry.ip == self.client_address[0]
                         and compare_digest(authorization, ('Bearer '+entry.token).encode('utf-8'))), None)

        def do_GET(self):
            if not self.allowed_host():
                return self.reply(403, {'error': 'Forbidden host'})
            route = urlsplit(self.path)
            path = route.path
            if path == '/healthz':
                return self.reply(200, {'ok': True, 'kind': 'radar-review', 'model_agreement': True,
                                        'historical_replay': True})
            if not web_origin:
                if path == '/api/radar/device-check':
                    board = self.authenticated_board()
                    ids = parse_qs(route.query)
                    device = ids.get('device_id', [''])[0]
                    site = ids.get('site_id', [''])[0]
                    if board is None or device not in board.device_ids or site != board.site_id:
                        return self.reply(403, {'error': 'Board or site authorization failed'})
                    return self.reply(200, {'ok': True, 'device_id': device, 'site_id': site,
                                            'site_name': site_name(site), 'model_agreement': True})
                return self.reply(404, {'error': 'Unknown route'})
            if path == '/':
                return self.reply(200, HTML.read_bytes(), 'text/html; charset=utf-8')
            with database(db) as connection:
                if path == '/api/review/events':
                    site = parse_qs(route.query).get('site_id', [None])[0]
                    if site and not SITE.fullmatch(site):
                        return self.reply(400, {'error': 'Invalid collection site'})
                    rows = connection.execute('''SELECT id, device, site_id, observed, received AS received_utc,
                        rad, xrf, verdict, reviewed, COALESCE(decision, ?) AS decision, evidence
                        FROM events WHERE (? IS NULL OR site_id=?)
                        ORDER BY verdict != ?, received DESC LIMIT 200''', (LEGACY, site, site, VERDICTS[0]))
                    items = []
                    for row in rows:
                        item = dict(row, site_name=site_name(row['site_id']))
                        item['replay_sample'] = json.loads(item.pop('evidence')).get('replay_sample')
                        items.append(item)
                    return self.reply(200, items)
                event_id = path.removeprefix('/api/review/events/')
                if EVENT_ID.fullmatch(event_id):
                    row = connection.execute('SELECT evidence, site_id, received FROM events WHERE id=?',
                                             (event_id,)).fetchone()
                    if row is not None:
                        evidence = json.loads(row['evidence'])
                        evidence.setdefault('decision', LEGACY)
                        evidence.update(site_id=row['site_id'], site_name=site_name(row['site_id']),
                                        received_utc=row['received'])
                        return self.reply(200, evidence)
            return self.reply(404, {'error': 'Unknown event'})

        def do_POST(self):
            path = urlsplit(self.path).path
            ingest = not web_origin and path == '/api/radar/events'
            review = web_origin and path == '/api/review/verdict'
            if not ingest and not review:
                return self.reply(404, {'error': 'Unknown route'})
            if ingest:
                board = self.authenticated_board()
                if board is None:
                    return self.reply(403, {'error': 'Board authorization failed'})
            if review and (not self.allowed_host() or self.headers.get('Origin') != web_origin):
                return self.reply(403, {'error': 'Open the review console locally'})
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= (MAX_BYTES if ingest else 1024):
                    return self.reply(413, {'error': 'Invalid body size'})
                self.connection.settimeout(5)
                item = json.loads(self.rfile.read(length))
                if ingest:
                    validate(item, board)
                    evidence = json.dumps(item, separators=(',', ':'), allow_nan=False)
                    with database(db) as connection:
                        connection.execute('''INSERT OR IGNORE INTO events
                            (id, device, observed, rad, xrf, verdict, received, evidence, site_id, decision)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                            (item['event_id'], item['device_id'], item['observed_utc'], item['radhar_score'],
                             item['xrf55_score'], VERDICTS[0], datetime.now(timezone.utc).isoformat(),
                             evidence, board.site_id, item.get('decision')))
                        stored = connection.execute('SELECT evidence FROM events WHERE id=?',
                                                    (item['event_id'],)).fetchone()
                    if json.loads(stored['evidence']) != item:
                        return self.reply(409, {'error': 'Event ID already has different evidence'})
                    return self.reply(200, {'accepted': True, 'event_id': item['event_id']})
                event_id, verdict = item['event_id'], item['verdict']
                if not EVENT_ID.fullmatch(event_id) or verdict not in VERDICTS[1:]:
                    raise ValueError('Invalid review')
                with database(db) as connection:
                    result = connection.execute('UPDATE events SET verdict=?, reviewed=? WHERE id=?',
                                                (verdict, datetime.now(timezone.utc).isoformat(), event_id))
                if not result.rowcount:
                    return self.reply(404, {'error': 'Unknown event'})
                return self.reply(200, {'saved': True})
            except (ValueError, TypeError, KeyError, OverflowError):
                return self.reply(400, {'error': 'Invalid radar event or review'})
            except TimeoutError:
                return self.reply(408, {'error': 'Read timed out'})

    return Handler


def load_boards(ip, data, registry, board_ip, device, site):
    tailnet = ipaddress.IPv4Network('100.64.0.0/10')
    if registry:
        entries = json.loads(registry.read_text(encoding='utf-8-sig'))
    else:
        aliases = ['orangepi5pro-radar'] if device == 'orangepi-2' and site == 'site-2' else []
        entries = [dict(ip=board_ip, site_id=site, device_id=device, legacy_device_ids=aliases,
                        token_file='radar.token')]
    if not isinstance(entries, list) or not entries:
        raise ValueError('Expected a nonempty list of registered boards')
    boards = []
    ids, tokens = set(), set()
    for entry in entries:
        board_ip = ipaddress.IPv4Address(entry['ip'])
        if not ((ip.is_loopback and board_ip.is_loopback) or (ip in tailnet and board_ip in tailnet)):
            raise ValueError('Use the Tailscale addresses of the center and boards')
        aliases = entry.get('legacy_device_ids', [])
        if not isinstance(aliases, list):
            raise ValueError('Legacy device IDs must be a list')
        device_ids = (entry['device_id'], *aliases)
        site_id = entry['site_id']
        if (any(not DEVICE.fullmatch(name) for name in device_ids) or not SITE.fullmatch(site_id)
                or len(set(device_ids)) != len(device_ids) or ids.intersection(device_ids)):
            raise ValueError('Invalid or repeated board identity')
        key = data/entry['token_file']
        if not key.exists():
            with key.open('x', encoding='ascii') as stream:
                stream.write(token_hex(32)+'\n')
        token = key.read_text(encoding='utf-8-sig').strip()
        if not EVENT_ID.fullmatch(token) or token in tokens:
            raise ValueError('Each board needs a valid and unique token')
        ids.update(device_ids)
        tokens.add(token)
        boards.append(Board(str(board_ip), site_id, device_ids, token))
    return boards


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--ingest-ip', required=True)
    identity = cli.add_mutually_exclusive_group(required=True)
    identity.add_argument('--board-ip')
    identity.add_argument('--boards', type=Path, help='JSON registry of boards, sites and token files')
    cli.add_argument('--device', default='orangepi-2')
    cli.add_argument('--site', default='site-2')
    cli.add_argument('--ingest-port', type=int, default=8766)
    cli.add_argument('--review-port', type=int, default=8767)
    cli.add_argument('--data', type=Path, required=True)
    args = cli.parse_args()
    args.data.mkdir(parents=True, exist_ok=True)
    try:
        ip = ipaddress.IPv4Address(args.ingest_ip)
        boards = load_boards(ip, args.data, args.boards, args.board_ip, args.device, args.site)
    except (OSError, ValueError, KeyError, TypeError) as error:
        cli.error(str(error))
    db = args.data/'review.sqlite3'
    init_database(db, boards)
    origin = f'http://127.0.0.1:{args.review_port}'
    with ThreadingHTTPServer((str(ip), args.ingest_port), handler(db, boards=boards)) as ingest:
        with ThreadingHTTPServer(('127.0.0.1', args.review_port), handler(db, boards=boards, web_origin=origin)) as web:
            print(f'Ingest http://{ip}:{args.ingest_port}/api/radar/events\nReview {origin}', flush=True)
            for board in boards:
                print(f'{board.device_ids[0]}: {board.site_id} ({board.ip})', flush=True)
            worker = Thread(target=ingest.serve_forever, daemon=True)
            worker.start()
            try:
                web.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                ingest.shutdown()
                worker.join()


if __name__ == '__main__':
    main()
