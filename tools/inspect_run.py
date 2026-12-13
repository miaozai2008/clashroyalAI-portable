"""Summarize a local AI run without a model, emulator, network or raw frame dump."""
import argparse
from collections import Counter
import json
import math
from pathlib import Path


def read_events(path):
    lines = path.read_text(encoding='utf-8-sig').splitlines(keepends=True)
    events, warnings = [], []
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as error:
            if index == len(lines) - 1 and not line.endswith(('\n', '\r')):
                warnings.append('Ignored an incomplete final JSONL line; the writer may still be running')
                break
            raise ValueError(f'{path.name}:{index + 1}: malformed complete JSON line') from error
        if not isinstance(row, dict) or not isinstance(row.get('kind'), str):
            raise ValueError(f'{path.name}:{index + 1}: expected an event with kind')
        events.append(row)
    return events, warnings


def timings(values):
    values = sorted(v for v in values if type(v) in (int, float) and math.isfinite(v) and v >= 0)
    if not values:
        return None
    return {'count': len(values), 'p50_ms': values[math.ceil(len(values) * .5) - 1],
            'p90_ms': values[math.ceil(len(values) * .9) - 1], 'max_ms': values[-1]}


def summarize(events):
    matches, current = [], None

    def begin(number):
        return {'number': number, 'decisions': 0, 'action_kinds': Counter(), 'capped_wait_decisions': 0,
                'longest_capped_wait_span_ms': 0, 'sent': 0, 'native_accepted': 0, 'native_rejected': 0,
                'pause_count': 0, 'telemetry_wait_count': 0, 'inference': [], 'ack_latency': [],
                'ability_sent':0,'ability_native_accepted':0,'ability_native_rejected':0,'ability_confirmed':0,
                'wait_start': None, 'wait_last': None, 'end_reason': None, 'execution': None}

    def finish():
        if current is None:
            return
        result = {k: v for k, v in current.items() if k not in ('inference', 'ack_latency', 'wait_start', 'wait_last')}
        result['action_kinds'] = dict(result['action_kinds'])
        result['inference'] = timings(current['inference'])
        result['submit_to_native_ack'] = timings(current['ack_latency'])
        matches.append(result)

    for row in events:
        kind = row['kind']
        if kind == 'match_start':
            finish()
            current = begin(row.get('number', len(matches) + 1))
        if current is None:
            continue
        if kind == 'decision':
            current['decisions'] += 1
            actions = row.get('actions', [])
            current['action_kinds'].update(a.get('kind', 'unknown') for a in actions)
            current['inference'].append(row.get('inference_ms'))
            tick = row.get('tick')
            waiting = (row.get('own_elixir_milli') == 10000 and type(tick) is int and actions
                       and all(a.get('kind') in ('wait', 'wait_until_affordable') for a in actions))
            if waiting:
                current['capped_wait_decisions'] += 1
                if current['wait_last'] is None or not 0 < tick - current['wait_last'] <= 20:
                    current['wait_start'] = tick
                current['wait_last'] = tick
                current['longest_capped_wait_span_ms'] = max(current['longest_capped_wait_span_ms'],
                                                           (tick - current['wait_start']) * 50)
            else:
                current['wait_start'] = current['wait_last'] = None
        elif kind == 'sent':
            current['sent'] += 1
        elif kind == 'ability_sent':
            current['ability_sent'] += 1
        elif kind == 'ability_result':
            if row.get('ok') is True:current['ability_native_accepted']+=1
            elif row.get('ok') is False:current['ability_native_rejected']+=1
        elif kind == 'ability_confirmed':
            current['ability_confirmed']+=1
        elif kind == 'play_result':
            if row.get('ok') is True:
                current['native_accepted'] += 1
            elif row.get('ok') is False:
                current['native_rejected'] += 1
            current['ack_latency'].append(row.get('send_to_native_ack_ms'))
        elif kind == 'paused':
            current['pause_count'] += 1
        elif kind == 'telemetry_wait':
            current['telemetry_wait_count'] += 1
        elif kind == 'match_end':
            current['end_reason'] = row.get('end_reason')
            report = row.get('execution', {})
            # Whitelist aggregate fields; do not copy arbitrary future log payloads.
            current['execution'] = {k: report[k] for k in ('actions', 'dropped', 'halted', 'queued') if k in report}
    finish()
    return {'schema': 'firstlight-run-inspection/1', 'event_counts': dict(Counter(r['kind'] for r in events)),
            'matches': matches,
            'interpretation': ['WAIT is the decoded output; ordinary logs do not establish its neural score or legality mask',
                               'Native acceptance is not server execution/animation confirmation',
                               'Wait span is a lower bound between consecutive logged decisions at 50 ms/tick; gaps over 20 ticks reset it',
                               'This summary omits raw frames, hello/account metadata and pause text; review separately before public sharing']}


def inspect_run(path):
    source = path / 'events.jsonl' if path.is_dir() else path
    events, warnings = read_events(source)
    return {**summarize(events), 'warnings': warnings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', type=Path, required=True, help='run directory or events.jsonl')
    parser.add_argument('--output', type=Path, help='optional new aggregate JSON file')
    args = parser.parse_args()
    try:
        result = json.dumps(inspect_run(args.run), ensure_ascii=False, indent=2) + '\n'
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open('x', encoding='utf-8') as stream:
                stream.write(result)
        else:
            print(result, end='')
    except (OSError, ValueError, TypeError) as error:
        parser.exit(1, f'Inspection failed: {error}\n')


if __name__ == '__main__':
    main()
