"""Run a read-only timing check against existing IWR6843AOP UART recordings."""

import argparse
from collections import deque
import json
import os
from pathlib import Path
import sys
from time import perf_counter, process_time, sleep

import numpy as np
import torch

try:
    from replay_dual_radar_prefill import (
        DualRadarReplay, PREFILL_PREFIX, STRIDE, WINDOW, load_fixtures, peak_rss_mib,
        summarize_latency, thermal_celsius,
    )
except ModuleNotFoundError as error:
    if error.name != 'replay_dual_radar_prefill':
        raise
    from replay_dual_radar_board import (
        DualRadarReplay, PREFILL_PREFIX, STRIDE, WINDOW, load_fixtures, peak_rss_mib,
        summarize_latency, thermal_celsius,
    )


BASE = Path(__file__).resolve().parent
POLL_SECONDS = .02


class FrameWindow:
    def __init__(self, runner, fold, on_score=None):
        self.runner = runner
        self.fold = fold
        self.on_score = on_score
        self.buffer = deque(maxlen=WINDOW)
        self.last_id = None
        self.segment = 0
        self.count = 0
        self.discontinuities = 0
        self.missing_ids = 0

    def push(self, frame_id, points):
        if self.last_id is not None and frame_id != self.last_id+1:
            self.discontinuities += 1
            self.missing_ids += max(0, frame_id-self.last_id-1)
            self.buffer.clear()
            self.count = 0
            self.segment += 1
            self.runner.reset()
        self.last_id = frame_id
        self.count += 1
        self.buffer.append((frame_id, points))
        if self.count == PREFILL_PREFIX:
            return self.run('prefill', frame_id)
        if self.count >= WINDOW and (self.count-WINDOW) % STRIDE == 0:
            return self.run('window', frame_id)
        return None

    def run(self, stage, frame_id):
        start = perf_counter()
        ids = np.array([item[0] for item in self.buffer], dtype=np.int64)
        points = []
        for local, (_, detections) in enumerate(self.buffer, 1):
            rows = detections.copy()
            rows[:, 0] = local
            points.append(rows)
        window = np.concatenate(points)
        if stage == 'prefill':
            valid = self.runner.prime(window, ids, self.segment, self.fold)
            new_frames = STRIDE if valid else 0
        else:
            score = self.runner.score(window, ids, self.segment, self.fold)
            valid = score['state']=='offline_score'
            new_frames = score['new_rad_frames']
            if self.on_score is not None:
                self.on_score(window, ids, self.segment, score)
        return dict(stage=stage, frame_end=frame_id, segment=self.segment, elapsed_s=perf_counter()-start,
                    state='timed' if valid else 'invalid', new_rad_frames=new_frames)


def follow_file(path, syncer, state, parser, to_points, follow, seconds, limit):
    results = []
    parsed = invalid = prediction_count = 0
    status = 'eof'
    before = thermal_celsius()
    peak = dict(before)
    clock, cpu = perf_counter(), process_time()
    with path.open('rb', buffering=0) as source:
        if follow:
            source.seek(0, 2)
        opened = os.fstat(source.fileno())
        identity = opened.st_dev, opened.st_ino
        while perf_counter()-clock < seconds:
            chunk = source.read(4096)
            if not chunk:
                if not follow:
                    break
                try:
                    current = path.stat()
                except FileNotFoundError:
                    status = 'file_removed'
                    break
                if (current.st_dev, current.st_ino) != identity or current.st_size < source.tell():
                    status = 'file_replaced'
                    break
                sleep(POLL_SECONDS)
                continue
            for raw in syncer.feed(chunk):
                decoded = parser(raw)
                if not decoded or decoded.get('error',0) not in (0,3):
                    invalid += 1
                    continue
                frame_id = int(decoded['frameNum'])
                parsed += 1
                entry = state.push(frame_id,to_points(decoded,0))
                if entry:
                    entry['bytes_awaiting_read'] = max(0,path.stat().st_size-source.tell()) if follow else None
                    results.append(entry)
                    if entry['stage']=='window':
                        prediction_count += 1
                    for key, value in thermal_celsius().items():
                        peak[key] = max(value,peak.get(key,value))
                    if limit and prediction_count>=limit:
                        break
            if limit and prediction_count>=limit:
                status = 'window_limit'
                break
        else:
            status = 'duration_complete'
    wall = perf_counter()-clock
    processing_cpu = process_time()-cpu
    windows = [row for row in results if row['stage']=='window']
    prep = [row for row in results if row['stage']=='prefill']
    report = dict(mode='follow' if follow else 'replay', completion=status, seconds=wall,
                  starting_thermal_c=before, peak_thermal_c=peak, frames_decoded=parsed, invalid_packets=invalid,
                  discarded_sync_bytes=syncer.garbage_bytes, false_magic=syncer.false_magic,
                  frame_discontinuities=state.discontinuities, missing_frame_ids=state.missing_ids,
                  windows=len(windows), valid_windows=sum(row['state']=='timed' for row in windows),
                  prefill_windows=len(prep),
                  timing=summarize_latency([row['elapsed_s'] for row in windows]) if windows else None,
                  prefill_timing=summarize_latency([row['elapsed_s'] for row in prep]) if prep else None,
                  window_service_over_2s=sum(row['elapsed_s']>2 for row in windows),
                  prefill_service_over_2s=sum(row['elapsed_s']>2 for row in prep),
                  cpu_core_percent=100*processing_cpu/wall, peak_rss_mib=peak_rss_mib())
    return report, results


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--raw', required=True, type=Path)
    cli.add_argument('--capture-project', required=True, type=Path)
    cli.add_argument('--out', required=True, type=Path)
    cli.add_argument('--follow', action='store_true')
    cli.add_argument('--seconds', type=float, default=90)
    cli.add_argument('--threads', type=int, default=3)
    cli.add_argument('--max-windows', type=int, default=0)
    opts = cli.parse_args()
    if opts.seconds <= 0 or opts.threads < 1 or opts.max_windows < 0:
        cli.error('seconds and threads must be positive, max-windows cannot be negative')
    if not (opts.capture_project/'radar_framing.py').is_file():
        cli.error('capture project must contain radar_framing.py')
    sys.path.insert(0, str(opts.capture_project.resolve()))
    from radar_framing import FrameSyncer
    from radar_parse import parse_frame, points_rows
    from voxelize import frame_voxel

    torch.set_num_threads(opts.threads)
    torch.set_num_interop_threads(1)
    runner = DualRadarReplay(BASE, frame_voxel)
    warm = load_fixtures(BASE/'fixtures.npz')[0]
    runner.score(*warm[2][0], warm[0], warm[1])
    runner.reset()
    result, batches = follow_file(opts.raw, FrameSyncer(), FrameWindow(runner,fold=1), parse_frame, points_rows,
                                  opts.follow, opts.seconds, opts.max_windows)
    result['threads'] = opts.threads
    result['raw_file'] = str(opts.raw)
    result['scope'] = 'Read-only stream timing. Historical head 1 is used for timing; no risk or alarm is emitted.'
    opts.out.mkdir(parents=True, exist_ok=True)
    dump = json.dumps(dict(summary=result, batches=batches), ensure_ascii=False, indent=2)
    (opts.out/'stream_health.json').write_text(dump, encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
