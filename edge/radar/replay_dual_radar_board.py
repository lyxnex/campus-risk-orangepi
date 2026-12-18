"""Portable, offline timing replay of RadHAR plus XRF55 on shared radar windows."""

import argparse
import json
from pathlib import Path
from time import perf_counter, process_time, sleep

import numpy as np
import torch

from aop_sparse_maps import sparse_maps


WINDOW, STRIDE, RADHAR_WINDOW = 75, 30, 60
PREFILL_PREFIX = WINDOW - STRIDE
THRESHOLD = .5
BASE = Path(__file__).resolve().parent


class DualRadarReplay:
    def __init__(self, model_dir, voxelize, use_cache=True, *, head_file='fold_heads.npz', executor=None):
        self.encoder = torch.jit.load(str(model_dir/'radhar_frames.ts'), map_location='cpu').eval()
        self.radhar = torch.jit.load(str(model_dir/'radhar_embedding.ts'), map_location='cpu').eval()
        self.xrf = torch.jit.load(str(model_dir/'xrf55_sparse_source.ts'), map_location='cpu').eval()
        with np.load(model_dir/head_file, allow_pickle=False) as bank:
            self.heads = {key: torch.from_numpy(bank[key].copy()) for key in bank.files}
        self.voxelize = voxelize
        self.use_cache = use_cache
        self.executor = executor
        self.reset()

    def reset(self):
        self.last_session = None
        self.last_end = None
        self.features = None
        self.rad_streak = 0
        self.joint_streak = 0

    def probability(self, label, embedding, fold):
        position = fold-1
        mean = self.heads[label+'_center'][position]
        scale = self.heads[label+'_spread'][position]
        weight = self.heads[label+'_weight'][position]
        bias = self.heads[label+'_bias'][position]
        z = ((embedding-mean)/scale).clamp(-5, 5)
        return float((z @ weight + bias).sigmoid())

    @staticmethod
    def valid_frames(points, frame_ids, count):
        return (frame_ids.shape == (count,) and np.issubdtype(frame_ids.dtype, np.integer)
                and np.all(np.diff(frame_ids)==1) and np.isfinite(points).all())

    def encode_tail(self, points, count, total):
        bins = points[:, 0].astype(np.int64)
        fresh = np.stack([self.voxelize(points[bins==frame][:, [2, 1, 3]])
                          for frame in range(total-count+1, total+1)])
        return self.encoder(torch.from_numpy(fresh))

    @torch.inference_mode()
    def prime(self, points, frame_ids, session, fold):
        """Use only frames 1–45, encoding frames 16–45 for the first RadHAR window."""
        self.reset()
        if not self.use_cache or not self.valid_frames(points, frame_ids, PREFILL_PREFIX):
            return False
        self.features = self.encode_tail(points, STRIDE, PREFILL_PREFIX)
        self.last_session = session, fold
        self.last_end = int(frame_ids[-1])
        return True

    @torch.inference_mode()
    def score_xrf(self, points, fold):
        embedding = self.xrf(torch.from_numpy(sparse_maps(points)[None]))[1][0]
        return self.probability('xrf', embedding, fold)

    @torch.inference_mode()
    def score(self, points, frame_ids, session, fold):
        if not self.valid_frames(points, frame_ids, WINDOW):
            self.reset()
            return dict(state='invalid_window', radhar_score=None, xrf55_score=None,
                        alarm=None, new_rad_frames=0)
        if (session, fold) != self.last_session or frame_ids[-1]-self.last_end != STRIDE:
            self.reset()
        new_count = STRIDE if self.use_cache and self.features is not None else RADHAR_WINDOW
        pending = self.executor.submit(self.score_xrf, points, fold) if self.executor else None
        encoded = self.encode_tail(points, new_count, WINDOW)
        history = torch.cat([self.features[-(RADHAR_WINDOW-STRIDE):], encoded]) if new_count==STRIDE else encoded
        radhar = self.probability('rad', self.radhar(history[None])[0], fold)
        xrf = pending.result() if pending else self.score_xrf(points, fold)
        if not np.isfinite([radhar, xrf]).all():
            self.reset()
            return dict(state='invalid_score', radhar_score=None, xrf55_score=None,
                        alarm=None, new_rad_frames=new_count)
        self.features = history
        self.last_session = session, fold
        self.last_end = int(frame_ids[-1])
        self.rad_streak = self.rad_streak+1 if radhar >= THRESHOLD else 0
        self.joint_streak = self.joint_streak+1 if radhar >= THRESHOLD and xrf >= THRESHOLD else 0
        return dict(state='offline_score', radhar_score=radhar, xrf55_score=xrf,
                    alarm=self.rad_streak>=3 or self.joint_streak>=2, new_rad_frames=new_count)


def load_fixtures(path):
    with np.load(path, allow_pickle=False) as bank:
        examples = []
        for i, record in enumerate(bank['recordings']):
            points = bank[f'points_{i}']
            starts = bank[f'starts_{i}']
            windows = []
            for first in starts:
                window = points[(points[:, 0] >= first) & (points[:, 0] < first+WINDOW)].copy()
                window[:, 0] -= first-1
                windows.append((window, np.arange(first, first+WINDOW, dtype=np.int64)))
            expected = bank[f'scores_{i}']
            examples.append((str(record), int(bank['folds'][i]), windows, expected))
        return examples


def thermal_celsius():
    readings = {}
    for zone in sorted(Path('/sys/class/thermal').glob('thermal_zone*')):
        try:
            name = (zone/'type').read_text().strip()
            value = float((zone/'temp').read_text())/1000
        except (OSError, ValueError):
            continue
        readings[f'{name}/{zone.name}'] = value
    return readings


def peak_rss_mib():
    try:
        import resource
    except ImportError:
        return None
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def summarize_latency(values):
    ms = np.asarray(values)*1000
    return dict(n=len(ms), mean_ms=float(ms.mean()), p95_ms=float(np.quantile(ms, .95)), max_ms=float(ms.max()))


def bench(runner, examples, passes, interval, prefill=False):
    rows = []
    prep_rows = []
    errors = []
    before = thermal_celsius()
    peak = dict(before)
    started, cpu_start = perf_counter(), process_time()
    deadline = started
    for repeat in range(passes):
        for name, fold, windows, expected in examples:
            runner.reset()
            if prefill:
                if interval:
                    sleep(max(0, deadline-perf_counter()))
                points, frame_ids = windows[0]
                begin = perf_counter()
                # The remaining 30 frames are unavailable until the next tick.
                if not runner.prime(points[points[:, 0]<=PREFILL_PREFIX], frame_ids[:PREFILL_PREFIX], name, fold):
                    raise ValueError(f'{name}: the cached prefix must contain 45 continuous frames')
                finish = perf_counter()
                deadline += interval
                prep_rows.append(dict(record=name, pass_index=repeat, elapsed_s=finish-begin,
                                      deadline_miss=bool(interval and finish>deadline), new_rad_frames=STRIDE))
            for index, (points, frame_ids) in enumerate(windows):
                if interval:
                    sleep(max(0, deadline-perf_counter()))
                begin = perf_counter()
                result = runner.score(points, frame_ids, name, fold)
                finish = perf_counter()
                if result['state'] != 'offline_score':
                    raise ValueError(f'{name}: replay rejected a stored window')
                scores = [result['radhar_score'], result['xrf55_score']]
                errors.append(float(np.max(np.abs(scores-expected[index]))))
                np.testing.assert_allclose(scores, expected[index], rtol=1e-4, atol=1e-5)
                rows.append(dict(record=name, fold=fold, pass_index=repeat, frame_end=int(frame_ids[-1]),
                                 initial=index==0, elapsed_s=finish-begin,
                                 deadline_miss=bool(interval and finish>deadline+interval), **result))
                for key, value in thermal_celsius().items():
                    peak[key] = max(value, peak.get(key, value))
                if interval:
                    deadline += interval
    wall, cpu = perf_counter()-started, process_time()-cpu_start
    steady = [r['elapsed_s'] for r in rows if not r['initial']]
    first = [r['elapsed_s'] for r in rows if r['initial']]
    stats = dict(steady=summarize_latency(steady), initial=summarize_latency(first), wall_s=wall,
                 cpu_s=cpu, cpu_core_percent=100*cpu/wall, peak_rss_mib=peak_rss_mib(),
                 total_frames_encoded=sum(r['new_rad_frames'] for r in rows+prep_rows),
                 service_over_2s=sum(r['elapsed_s']>2 for r in rows),
                 schedule_misses=sum(r['deadline_miss'] for r in rows),
                 initial_schedule_misses=sum(r['deadline_miss'] for r in rows if r['initial']),
                 steady_schedule_misses=sum(r['deadline_miss'] for r in rows if not r['initial']),
                 board_temp_start_c=before, board_temp_peak_c=peak, max_score_delta=max(errors))
    if prep_rows:
        stats['prefill'] = summarize_latency([r['elapsed_s'] for r in prep_rows])
        stats['prefill_schedule_misses'] = sum(r['deadline_miss'] for r in prep_rows)
    return stats, rows


def main():
    from voxelize import frame_voxel

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--out', type=Path, required=True)
    cli.add_argument('--threads', type=int, default=1)
    cli.add_argument('--passes', type=int, default=1)
    cli.add_argument('--interval', type=float, default=0)
    cli.add_argument('--compare-full', action='store_true')
    cli.add_argument('--prefill', action='store_true',
                     help='Encode the first 30 RadHAR frames one acquisition tick before the first prediction')
    args = cli.parse_args()
    if args.threads < 1 or args.passes < 1 or args.interval < 0:
        cli.error('threads and passes must be positive, interval must be nonnegative')
    torch.set_num_threads(args.threads)
    torch.set_num_interop_threads(1)
    examples = load_fixtures(BASE/'fixtures.npz')
    cached = DualRadarReplay(BASE, frame_voxel)
    warm = examples[0]
    cached.score(*warm[2][0], warm[0], warm[1])
    stats, rows = bench(cached, examples, args.passes, args.interval, prefill=args.prefill)
    output = dict(scope='Offline fixture replay, with historical held-out risk heads. '
                        'No serial input, foreground decision, service change or alert output.',
                  threads=args.threads, interval_s=args.interval, prefill=args.prefill, cached=stats, windows=rows)
    if args.compare_full:
        cached.use_cache = False
        full, full_rows = bench(cached, examples, args.passes, args.interval)
        pairs = [(a,b) for a,b in zip(rows, full_rows)]
        assert len(rows)==len(full_rows)
        for first, second in pairs:
            assert (first['record'], first['frame_end'], first['alarm']) == (
                second['record'], second['frame_end'], second['alarm'])
            np.testing.assert_allclose([first['radhar_score'], first['xrf55_score']],
                                       [second['radhar_score'], second['xrf55_score']], atol=1e-6, rtol=1e-6)
        output['full_recompute'] = full
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out/'dual_radar_replay.json').write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding='utf8')
    print(json.dumps({key:value for key,value in output.items() if key!='windows'}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
