"""Compare native hand rotation and terminal evidence with saved RoyaleBot events.

Offline only. An observed rotation is neither an input ACK nor proof of placement.
"""
import argparse
from bisect import bisect_right
from collections import Counter
import json
from pathlib import Path

if __package__:
    from .inspect_run import read_events, timings
else:
    from inspect_run import read_events, timings


if not __package__:
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from native_channel.rotation import rotation


def audit(folder):
    events, warnings = read_events(folder / 'events.jsonl')
    frames, terminals, errors = [], {}, []
    with (folder / 'towers.jsonl').open(encoding='utf-8-sig') as stream:
        for line in stream:
            row = json.loads(line)
            if row.get('full_state'):
                state = row['full_state']
                frames.append((row['host_monotonic'], row['generation'], row['tick'],
                               {k: state[k] for k in ('owner','deck','hand','cycle')}))
            elif row.get('full_state_error'):
                errors.append((row['host_monotonic'], row['generation'], row['full_state_error']))
            elif row.get('schema') == 'firstlight-terminal/1' and row['kind'] == 'battle_terminal':
                terminals[row['generation']] = row
    times = [f[0] for f in frames]
    if times != sorted(times):
        raise ValueError('non-monotonic capture log')
    results = {e['id']: e for e in events if e['kind'] == 'play_result'}
    boundaries = [e for e in events if e['kind'] in ('sent', 'ability_sent', 'match_start', 'match_end')]
    plays, endings, delays, ack_delays = Counter(), Counter(), [], []
    start = None
    for i, event in enumerate(boundaries):
        t = event['host_monotonic']
        pos = bisect_right(times, t) - 1
        if event['kind'] == 'match_start':
            start = t
            continue
        if event['kind'] == 'match_end':
            if event.get('end_reason') == 'game_over':
                native = terminals.get(frames[pos][1]) if pos >= 0 else None
                winner = (event.get('terminal') or {}).get('winner')
                if (not native or start is None or not start <= native['host_monotonic'] <= t + 1
                        or native['winner'] not in (0,1) or winner not in (0,1)):
                    endings['unknown'] += 1
                else:
                    endings['agree' if native['winner'] == winner else 'disagree'] += 1
            start = None
            continue
        if event.get('action_kind') != 'play_card':
            continue
        result = results.get(event['id'], {})
        ack = {True: 'accepted', False: 'rejected'}.get(result.get('ok'), 'missing')
        ack_delays.append(result.get('send_to_native_ack_ms'))
        limit = min(t + 3, boundaries[i+1]['host_monotonic'] if i+1 < len(boundaries) else t + 3)
        while pos >= 0 and times[pos] >= t - 1.5 and frames[pos][2] > event['frame_tick']:
            pos -= 1
        evidence = 'no_baseline'
        if (pos >= 0 and start is not None and times[pos] >= max(t - 1.5, start - 0.25)
                and frames[pos][2] == event['frame_tick']):
            _, generation, tick, before = frames[pos]
            evidence = 'no_change'
            for j in range(pos+1, len(frames)):
                received, gen, current, after = frames[j]
                if gen != generation or received > limit:
                    break
                if current <= event['reference_tick'] or received < t:
                    continue
                if after['hand'] == before['hand'] and after['cycle'] == before['cycle']:
                    continue
                if rotation(before, after, event['request']['slot']):
                    evidence = 'rotation'
                    delays.append(round((received - t) * 1000))
                else:
                    evidence = 'different_change'
                break
            if evidence == 'no_change':
                if any(t <= ts <= limit and gen == generation and reason.startswith('hero_controller_')
                       for ts, gen, reason in errors):
                    evidence = 'controller_gap'
                elif t <= terminals.get(generation, {}).get('host_monotonic', -1) <= limit + .25:
                    evidence = 'terminal_window'
        plays[ack + '_' + evidence] += 1
    return dict(plays=plays, terminal_winners=endings, native_terminals=len(terminals),
                send_to_rotation=timings(delays), send_to_ack=timings(ack_delays), warnings=warnings)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runs', type=Path, nargs='+')
    print(json.dumps({p.name: audit(p) for p in parser.parse_args().runs}, indent=2))
