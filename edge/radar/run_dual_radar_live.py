"""Follow the capture service's raw files and deliver candidates for human review."""

import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import sys
from threading import Event, Thread
from time import monotonic, sleep
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

import numpy as np
import torch

from aop_background import background, present, retain
from aop_capture_replay import CFG_HASH, STRIDE, WINDOW, load_capture, read_json
from observe_dual_radar_stream import FrameWindow, POLL_SECONDS
from radar_agreement import DAILY, LIVE_WINDOWS, RISK, RadarAgreement
from replay_dual_radar_board import DualRadarReplay, peak_rss_mib, thermal_celsius


HERE = Path(__file__).resolve().parent
FPS = 15
MAX_EVIDENCE_POINTS = 6000


def log(**entry):
    print(json.dumps(entry, ensure_ascii=False), flush=True)


def check_config(config):
    if (not CFG_HASH.startswith(config['sha256']) or len(config['sha256']) < 16
            or not 14.9 <= config['fps'] <= 15.1):
        raise ValueError('Expected the validated CFAR12 configuration at 15 FPS')
    path = Path(config['path'])
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != CFG_HASH:
        raise ValueError('Capture configuration file does not match CFAR12')


def calibration(args):
    paths = [args.empty_cal, args.empty_check, args.stand_check]
    if len({path.resolve() for path in paths}) != len(paths):
        raise ValueError('Use separate calibration, empty check and standing recordings')
    captures = [load_capture(path) for path in paths]
    if len({entry[2]['raw_sha256'] for entry in captures}) != len(paths):
        raise ValueError('Background acceptance requires independent recordings')
    device_ports = []
    for path in paths:
        status = read_json(path/'status.json')
        device_ports.append(status['ports']['data'])
    if len(set(device_ports)) != 1:
        raise ValueError('Use the same radar for all calibration recordings')
    anchors = background(captures[0][0])
    counts = []
    for points, count, _ in captures[1:]:
        foreground = points[retain(points, anchors)]
        votes = []
        for first in range(1, count-WINDOW+2, STRIDE):
            window = foreground[(foreground[:, 0] >= first) & (foreground[:, 0] < first+WINDOW)]
            votes.append(present(window, first, WINDOW))
        counts.append((sum(votes), len(votes)))
    empty, stand = counts
    log(state='background_check', empty_presence=empty, standing_presence=stand, anchors=len(anchors))
    if empty[1] < 3 or empty[0] or stand[1] < 3 or stand[0]/stand[1] < .8:
        raise ValueError('Background check requires zero occupied empty windows and at least 80% standing presence')
    return anchors, device_ports[0]


class Outbox:
    def __init__(self, directory, endpoint, token):
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.directory, self.endpoint, self.token = directory, endpoint, token
        self.stop = Event()
        self.worker = Thread(target=self.deliver, daemon=True)

    def __enter__(self):
        self.worker.start()
        return self

    def __exit__(self, error_type, *_):
        if error_type is None:
            deadline = monotonic()+5
            while monotonic() < deadline and next(self.directory.glob('*.json'), None):
                sleep(.1)
        self.stop.set()
        self.worker.join(6)

    def enqueue(self, data):
        path = self.directory/(data['event_id']+'.json')
        temp = path.with_suffix('.tmp')
        with temp.open('w', encoding='utf-8') as output:
            json.dump(data, output, separators=(',', ':'), allow_nan=False)
            output.flush()
            os.fsync(output.fileno())
        temp.replace(path)

    def deliver(self):
        delay = 1
        while not self.stop.is_set():
            try:
                for path in sorted(self.directory.glob('*.json'), key=lambda item: item.stat().st_mtime):
                    if self.stop.is_set():
                        return
                    request = Request(self.endpoint, data=path.read_bytes(), method='POST', headers={
                        'Authorization': 'Bearer '+self.token, 'Content-Type': 'application/json',
                    })
                    with urlopen(request, timeout=4) as response:
                        ack = json.load(response)
                    if ack.get('event_id') != path.stem or ack.get('accepted') is not True:
                        raise ValueError('Incorrect center acknowledgement')
                    path.unlink()
                    log(state='delivered', event_id=path.stem)
                delay = 1
            except (OSError, ValueError) as error:
                log(state='upload_retry', error=str(error), retry_seconds=delay)
                self.stop.wait(delay)
                delay = min(30, delay*2)
                continue
            self.stop.wait(.5)


class Screening:
    def __init__(self, runner, anchors, outbox, device, session, model, *, site_id=None, replay_sample=None):
        self.runner, self.anchors, self.outbox = runner, anchors, outbox
        self.device, self.session, self.model = device, session, model
        self.site_id = site_id
        self.replay_sample = replay_sample
        self.votes = RadarAgreement()
        self.evidence = None
        self.interval_windows = 0
        self.occupied_windows = 0
        self.emitted = False
        self.segment = None
        self.windows = 0

    def __call__(self, points, ids, segment, score):
        self.windows += 1
        if segment != self.segment or score['state'] != 'offline_score':
            self.finish(complete=False)
        self.segment = segment
        occupied = None
        if self.anchors is not None:
            occupied = present(points[retain(points, self.anchors)], 1, WINDOW)
        elif self.replay_sample:
            occupied = bool(len(points))
        log(state='scored', presence=occupied, segment=segment,
            frame_end=int(ids[-1]), radhar_score=score['radhar_score'], xrf55_score=score['xrf55_score'])
        if score['state'] != 'offline_score':
            return
        self.interval_windows += 1
        if occupied:
            self.occupied_windows += 1
            if self.votes.push(score['radhar_score'], score['xrf55_score']):
                self.evidence = points, ids, score
        else:
            self.votes.rad_run = 0
        if self.votes.decision() == RISK and not self.emitted:
            self.emit(RISK)
        if self.interval_windows == LIVE_WINDOWS:
            self.finish(complete=True)

    def finish(self, *, complete):
        if self.occupied_windows and not self.emitted:
            decision = self.votes.decision()
            if decision != DAILY or (complete and self.occupied_windows == self.interval_windows):
                self.emit(decision)
        self.votes = RadarAgreement()
        self.evidence = None
        self.interval_windows = self.occupied_windows = 0
        self.emitted = False

    def emit(self, decision):
        self.emitted = True
        log(state='decision', decision=decision, segment=self.segment, windows=self.interval_windows,
            radhar_vote=self.votes.rad_vote, xrf55_vote=self.votes.xrf_vote)
        if decision != DAILY and self.outbox is not None:
            points, ids, score = self.evidence
            key = f'{self.device}:{self.site_id}:{self.session}:{self.segment}:{ids[-1]}:agreement'
            if self.replay_sample:
                key += ':'+self.replay_sample
            count = len(points)
            indices = np.arange(count) if count <= MAX_EVIDENCE_POINTS else (
                np.arange(MAX_EVIDENCE_POINTS)*count//MAX_EVIDENCE_POINTS)
            event = dict(
                event_id=hashlib.sha256(key.encode()).hexdigest(), device_id=self.device,
                site_id=self.site_id, model=self.model,
                decision=decision, radhar_vote=self.votes.rad_vote, xrf55_vote=self.votes.xrf_vote,
                observed_utc=datetime.now(timezone.utc).isoformat(), frame_start=int(ids[0]),
                frame_end=int(ids[-1]), radhar_score=score['radhar_score'], xrf55_score=score['xrf55_score'],
                raw_points=count, points=np.round(points[indices, :5].astype('float64'), 4).tolist(),
            )
            if self.replay_sample:
                event['replay_sample'] = self.replay_sample
            self.outbox.enqueue(event)


def follow(args, state, status, decoder):
    syncer, parse_frame, points_rows = decoder
    deadline = monotonic()+args.seconds if args.seconds else float('inf')
    data = args.capture/'data'/'radar_raw'
    seen = set()
    frame_count = invalid = 0
    timing = deque(maxlen=900)
    windows_over_2s = 0
    while monotonic() < deadline:
        next_file = next((path for path in sorted(data.glob('*.bin')) if path not in seen), None)
        if next_file is None:
            if args.replay or read_json(args.capture/'status.json')['state'] == 'stopped':
                break
            sleep(POLL_SECONDS)
            continue
        seen.add(next_file)
        with next_file.open('rb') as source:
            while monotonic() < deadline:
                chunk = source.read(4096)
                for packet in syncer.feed(chunk):
                    decoded = parse_frame(packet)
                    if not decoded or decoded.get('error', 0) not in (0, 3):
                        invalid += 1
                        continue
                    frame_count += 1
                    batch = state.push(int(decoded['frameNum']), points_rows(decoded, 0))
                    if batch and batch['stage'] == 'window':
                        batch['bytes_awaiting_read'] = max(0, next_file.stat().st_size-source.tell())
                        log(state='timing', peak_rss_mib=peak_rss_mib(), temperature_c=thermal_celsius(), **{
                            key: value for key, value in batch.items() if key != 'state'})
                        timing.append(batch['elapsed_s'])
                        windows_over_2s += batch['elapsed_s'] > 2
                if chunk:
                    continue
                current = read_json(args.capture/'status.json')
                if current['session'] != status['session']:
                    raise ValueError('Capture restarted. Start the radar follower for its new session.')
                if (args.replay or current['state'] == 'stopped'
                        or any(path not in seen for path in data.glob('*.bin'))):
                    break
                if current.get('last_error'):
                    raise ValueError('Capture service reports an error')
                sleep(POLL_SECONDS)
    state.on_score.finish(complete=False)
    log(state='finished', frames=frame_count, windows=state.on_score.windows, invalid=invalid,
        discontinuities=state.discontinuities, missing_frames=state.missing_ids,
        timing_p95_ms=float(np.percentile(timing, 95))*1000 if timing else None,
        timing_sample_windows=len(timing), windows_over_2s=windows_over_2s,
        discarded_bytes=syncer.garbage_bytes, pending_bytes=syncer.pending_bytes())


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('capture-project', 'capture', 'empty-cal', 'empty-check', 'stand-check', 'token-file',
                 'outbox'):
        cli.add_argument('--'+name, type=Path, required=name in ('capture-project', 'capture'))
    cli.add_argument('--models', type=Path, default=HERE)
    cli.add_argument('--center-url', help='Full /api/radar/events URL')
    cli.add_argument('--device', help='Board ID registered at the center')
    cli.add_argument('--site', help='Collection site ID, for example site-2')
    cli.add_argument('--threads', type=int, default=3)
    cli.add_argument('--seconds', type=float, default=0, help='0 follows the full capture')
    cli.add_argument('--replay', action='store_true', help='Read a stopped capture')
    cli.add_argument('--replay-sample', help='Offline sample name. With --replay and a center URL, send marked replay events.')
    cli.add_argument('--serial', action='store_true', help='Evaluate models in series for board comparison')
    args = cli.parse_args()
    if (args.threads < 1 or args.seconds < 0
            or (args.device is not None and not re.fullmatch(r'[\w.-]{1,64}', args.device))
            or (args.site is not None and not re.fullmatch(r'site-[1-9][0-9]{0,3}', args.site))):
        cli.error('Invalid threads, duration or device')
    paths = (args.empty_cal, args.empty_check, args.stand_check)
    if any(paths) and not all(paths):
        cli.error('Provide both empty recordings and the standing recording')
    if args.replay_sample and (not args.replay or not re.fullmatch(r'[a-zA-Z0-9_.-]{1,64}', args.replay_sample)):
        cli.error('A replay sample requires --replay and a valid sample name')
    if args.center_url and (not args.token_file or not args.outbox
                            or (args.replay and not args.replay_sample) or (not args.replay and not all(paths))):
        cli.error('Uploads require a token and outbox, plus a named replay or an accepted live calibration')
    if args.center_url:
        if not args.device or not args.site:
            cli.error('Uploads require the registered --device and --site')
        endpoint = urlsplit(args.center_url)
        try:
            address = ipaddress.IPv4Address(endpoint.hostname)
        except ValueError:
            cli.error('Use the center Tailscale IPv4 address')
        if (address not in ipaddress.IPv4Network('100.64.0.0/10')
                or endpoint.scheme != 'http' or endpoint.path != '/api/radar/events'
                or endpoint.username or endpoint.query or endpoint.fragment):
            cli.error('Expected the local center Tailscale /api/radar/events URL')
    sys.path.insert(0, str(args.capture_project.resolve()))
    from radar_framing import FrameSyncer
    from radar_parse import parse_frame, points_rows
    from voxelize import frame_voxel

    status_path = args.capture/'status.json'
    while not status_path.exists() and not args.replay:
        sleep(.2)
    status = read_json(status_path)
    if args.replay and (status['state'] != 'stopped' or status.get('last_error')):
        cli.error('Select a completed, clean recording to replay')
    if not args.replay and status['state'] == 'stopped':
        cli.error('Select a fresh live capture directory')
    if args.center_url and not args.replay:
        check_config(status['cfg'])
    else:
        tag = status['cfg']['sha256']
        if len(tag) < 16 or not CFG_HASH.startswith(tag):
            cli.error('Expected a CFAR12 capture')
    anchors, calibration_port = calibration(args) if all(paths) else (None, None)
    if args.center_url and not args.replay and status['ports']['data'] != calibration_port:
        cli.error('Active radar differs from the calibrated radar')
    torch.set_num_threads(args.threads)
    torch.set_num_interop_threads(1)
    model_id = 'dual-radar-'+read_json(args.models/'live_heads.json')['head_sha256'][:12]
    if args.center_url:
        token = args.token_file.read_text(encoding='utf-8-sig').strip()
        if not re.fullmatch(r'[a-f0-9]{64}', token):
            cli.error('Expected the radar token created by the center')
        if args.replay:
            with urlopen(args.center_url.removesuffix('/api/radar/events')+'/healthz', timeout=5) as response:
                if not json.load(response).get('historical_replay'):
                    cli.error('The center does not accept historical replay events')
    with ExitStack() as lifecycle:
        pool = None if args.serial else lifecycle.enter_context(ThreadPoolExecutor(max_workers=1))
        runner = DualRadarReplay(args.models, frame_voxel, head_file='live_heads.npz', executor=pool)
        # Warm-up with an empty point cloud, so the deployment package contains no recordings.
        points = np.empty((0, 7), dtype=np.float32)
        runner.score(points, np.arange(1, WINDOW+1), 'warmup', 1)
        runner.reset()
        if args.center_url and not args.replay:
            # A live capture is processed once; retried HTTP requests use the durable outbox.
            with (args.capture/'radar-forwarding.json').open('x', encoding='utf-8') as marker:
                json.dump(dict(session=status['session'], model=model_id, device_id=args.device,
                               site_id=args.site), marker)
        outbox = lifecycle.enter_context(Outbox(args.outbox, args.center_url, token)) if args.center_url else None
        session = f'{args.capture.resolve()}:{status["session"]}'
        if args.replay_sample:
            session += ':'+uuid4().hex
        screening = Screening(runner, anchors, outbox, args.device, session, model_id,
                              site_id=args.site, replay_sample=args.replay_sample)
        log(state='ready', upload=bool(outbox), parallel=not args.serial, threads=args.threads, model=model_id,
            device_id=args.device, site_id=args.site, replay_sample=args.replay_sample)
        try:
            follow(args, FrameWindow(runner, 1, screening), status, (FrameSyncer(), parse_frame, points_rows))
        except KeyboardInterrupt:
            screening.finish(complete=False)
            log(state='interrupted')


if __name__ == '__main__':
    main()
