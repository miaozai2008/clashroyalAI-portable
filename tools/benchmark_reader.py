"""Measure reader cadence and model latency from an AI run, entirely offline."""
import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))


def rows(path):
    with path.open(encoding='utf-8') as stream:
        for line in stream:
            yield json.loads(line)


def distribution(values):
    if not values:
        return {'count': 0}
    ordered = sorted(values)
    return {'count': len(ordered), 'p50': round(ordered[math.ceil(len(ordered)*.5)-1], 3),
            'p95': round(ordered[math.ceil(len(ordered)*.95)-1], 3),
            'max': round(ordered[-1], 3), 'over_250': sum(value > 250 for value in ordered)}


def measure(folder, on_capture=None):
    samples = defaultdict(list)
    rejected = Counter()
    schemas = Counter()
    late_tick_gaps = 0
    previous = None
    for row in rows(folder / 'towers.jsonl'):
        if row.get('kind') == 'battle_terminal':
            previous = None
        if row.get('kind') != 'tower_runtime':
            continue
        if not row.get('active'):
            previous = None
            continue
        if previous and (row['battle'] != previous['battle'] or row['tick'] < previous['tick']
                         or row.get('generation') != previous.get('generation')):
            previous = None
        if 'full_capture_ns' in row:
            outcome = 'accepted_capture' if 'full_state' in row else 'rejected_capture'
            samples[outcome].append(row['full_capture_ns'] / 1e6)
        if error := row.get('full_state_error'):
            rejected[error] += 1
        if 'full_state' not in row:
            continue
        schemas[row['full_state'].get('public_runtime_schema', 'legacy')] += 1
        if previous:
            device_ms = (row['sample_ns'] - previous['sample_ns']) / 1e6
            host_ms = (row['host_monotonic'] - previous['host_monotonic']) * 1000
            samples['device_interval'].append(device_ms)
            samples['host_interval'].append(host_ms)
            late_tick_gaps += row['tick'] - previous['tick'] > 5
        if on_capture:
            on_capture(row, previous is None)
        previous = row

    sends = {}
    accepted = 0
    if (folder / 'events.jsonl').exists():
        for row in rows(folder / 'events.jsonl'):
            kind = row.get('kind')
            if kind == 'decision':
                samples['recorded_model'].append(row['inference_ms'])
                samples['host_frame_to_decision'].append(row['frame_age_ms'])
            elif kind == 'sent':
                sends[row['id']] = row
                if 'frame_age_ms' in row:
                    samples['host_frame_to_play'].append(row['frame_age_ms'])
            elif kind in ('play_result','native_ack') and row.get('ok') and row['id'] in sends:
                sent = sends.pop(row['id'])
                accepted += 1
                received = row.get('host_received_at')
                if kind == 'native_ack':
                    samples['host_send_to_native_ack'].append((row['host_monotonic'] - sent['host_monotonic']) * 1000)
                elif received is not None and 'frame_age_ms' in sent:
                    samples['host_frame_to_legacy_ack'].append(
                        sent['frame_age_ms'] + (received - sent['host_monotonic']) * 1000)
    return {'capture_schemas': dict(schemas), 'capture_errors': dict(rejected),
            'capture_gaps_over_five_ticks': late_tick_gaps, 'recorded_play_acks': accepted,
            'timing_ms': {key: distribution(values) for key, values in samples.items()}}


class Replay:
    def __init__(self, limit):
        from portable_config import bootstrap, get_config
        bootstrap()
        import torch
        from cr_rl_adapter import load_policy_checkpoint

        torch.set_num_threads(1)
        self.loaded = load_policy_checkpoint(get_config().path('checkpoint'), device='cpu')
        self.limit = limit
        self.frames = 0
        self.skipped = Counter()
        self.timings = defaultdict(list)
        self.policy = None

    def __call__(self, row, new_battle):
        if self.frames >= self.limit:
            return
        from contracts import UnsupportedFrame
        from cr_rl_adapter import CrRlPolicy
        from hero_registry import HEROES
        from native_frames import NativeFrameDecoder, NativeFrameUnavailable
        from tower_telemetry import TelemetryUnavailable, select_snapshot

        if new_battle:
            if self.policy and self.policy.session:
                self.policy.session.end_episode()
            self.decoder = NativeFrameDecoder()
            self.policy = None
        start = time.perf_counter_ns()
        try:
            frame = self.decoder.convert(row)
            actor = frame.meta['local_team']
            received = row['host_monotonic']
            try:
                frame.meta['tower_runtime'] = select_snapshot([(received, row)], frame, received, received)
            except TelemetryUnavailable:
                frame.meta['tower_runtime'] = None
            if self.policy is None:
                self.policy = CrRlPolicy(self.loaded, actor, hero_cards=HEROES)
            model_start = time.perf_counter_ns()
            decision = self.policy.step(frame)
        except (NativeFrameUnavailable, TelemetryUnavailable, UnsupportedFrame) as error:
            self.skipped[str(error)] += 1
            return
        end = time.perf_counter_ns()
        if decision is None:
            return
        self.frames += 1
        self.timings['decode_and_bridge'].append((model_start - start) / 1e6)
        self.timings['model'].append((end - model_start) / 1e6)
        self.timings['decode_through_decision'].append((end - start) / 1e6)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', type=Path, required=True)
    parser.add_argument('--replay-frames', type=int, default=0,
                        help='run up to this many model decisions against the raw snapshot log')
    args = parser.parse_args()
    if args.replay_frames < 0:
        parser.error('--replay-frames must be nonnegative')
    replay = Replay(args.replay_frames) if args.replay_frames else None
    result = measure(args.run, replay)
    if replay:
        result['cpu_replay'] = {'skipped': dict(replay.skipped),
            'timing_ms': {key: distribution(values) for key, values in replay.timings.items()}}
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
