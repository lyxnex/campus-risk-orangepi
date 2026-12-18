"""Read and verify stored AOP UART recordings."""

import hashlib
import json

import numpy as np


CFG_HASH = 'cea2a84aeed62d3a65850b85e0d6eafea23cb44402afb72deb811e9a4cde3cdc'
WINDOW, STRIDE = 75, 30


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def decode(folder, parser, *, raw_dir=None):
    syncer, parse_frame, points_rows = parser
    status = read_json(folder / 'status.json')
    if status['state'] != 'stopped' or status.get('last_error'):
        raise ValueError('Capture did not stop cleanly')
    if not CFG_HASH.startswith(status['cfg']['sha256']):
        raise ValueError('Capture configuration does not match the fixed CFAR12 file')
    if not 14.9 <= status['cfg']['fps'] <= 15.1:
        raise ValueError('Expected the 15 FPS radar configuration')
    packet_digest = hashlib.sha256()
    frames, indices = [], []
    raw_dir = raw_dir if raw_dir is not None else folder / 'data' / 'radar_raw'
    files = sorted(raw_dir.glob('*.bin'))
    if not files:
        raise ValueError('No raw radar BIN files')
    for file in files:
        with file.open('rb') as stream:
            for chunk in iter(lambda: stream.read(2**20), b''):
                packet_digest.update(chunk)
                for packet in syncer.feed(chunk):
                    frame = parse_frame(packet)
                    if not frame or frame.get('error', 0) not in (0, 3):
                        raise ValueError('Invalid decoded packet')
                    indices.append(int(frame['frameNum']))
                    frames.append(points_rows(frame, 0))
    index = np.array(indices, dtype=np.int64)
    if len(index) < WINDOW or not np.all(np.diff(index) > 0):
        raise ValueError('Too few frames or non-increasing frame identifiers')
    if abs(len(index) - status['frames']) > 1:
        raise ValueError('Raw frame count differs from the logged frame count')
    tail_bytes = syncer.pending_bytes()
    if syncer.false_magic or syncer.garbage_bytes or tail_bytes:
        raise ValueError('Raw stream includes a partial packet or synchronization error')
    stats = dict(record=folder.name, raw_sha256=packet_digest.hexdigest(), frames=len(index),
                 estimated_seconds=round((index[-1] - index[0] + 1).item() / 15, 2),
                 missing_frame_ids=int(np.sum(np.diff(index) - 1)),
                 empty_frames=sum(not len(p) for p in frames),
                 points_per_frame=round(sum(len(p) for p in frames) / len(frames), 3),
                 trailing_partial_bytes=tail_bytes)
    return index, frames, stats


def load_capture(folder):
    from radar_framing import FrameSyncer
    from radar_parse import parse_frame, points_rows

    ids, frames, info = decode(folder, (FrameSyncer(), parse_frame, points_rows))
    if info['missing_frame_ids']:
        raise ValueError(f'Capture has missing frames: {folder}')
    indexed = []
    for i, frame in enumerate(frames, 1):
        point_rows = frame.copy()
        point_rows[:, 0] = i
        indexed.append(point_rows)
    return np.concatenate(indexed), len(ids), info
