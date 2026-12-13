"""Reconcile completed local training logs with the independent reader. Offline only."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

if not __package__:
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from native_channel.rotation import rotation


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def rows(path):
    with path.open(encoding='utf-8') as stream:
        for line in stream:
            yield json.loads(line)


def audit(folder):
    log = folder/'events.jsonl'
    reader = folder/'towers.jsonl'
    events = list(rows(log))
    if not events or events[0]['kind']!='connected':
        raise ValueError(f'{folder.name} has no completed session')
    inputs = {(r['generation'],r['tick']):r['full_state'] for r in rows(reader) if r.get('full_state')}
    header = dict(run=folder.name,apk=events[0]['apk'],events_sha256=digest(log),reader_sha256=digest(reader))
    # Each fresh executor can start its IDs at 1. Never pair events across matches.
    completed = []
    begin = 1
    for index,event in enumerate(events):
        if event['kind']=='match_end':
            completed.append(audit_match(events[0],events[begin:index+1],inputs))
            begin = index+1
    if not completed or any(e['kind'] in ('match_start','sent','native_ack','confirmed') for e in events[begin:]):
        raise ValueError(f'{folder.name} has an incomplete session')
    if len(completed)==1:
        return dict(header,**completed[0])
    return dict(header,matches=completed)


def audit_match(start,events,inputs):
    end = events[-1]
    result = dict(mode=end['execution']['mode'],limit=start['limit'],frames=end['frames'],decisions=end['decisions'],
                  outcome=end['end_reason'],terminal=end['terminal'],pending=end['execution']['pending'])
    if not start['execute']:
        if any(e['kind'] in ('sent','native_ack','confirmed') for e in events):
            raise ValueError('Submission on validation-only connection')
        checks = [r for r in events if r['kind']=='validation']
        passed = [r for r in checks if r['result']=='checked']
        result['validation'] = dict(results=dict(Counter(r['result'] for r in checks)),
            cards=sorted({r['card'] for r in passed if r['action']=='play_card'}),
            skills=sorted({r['card'] for r in passed if r['action']=='activate_ability'}),
            max_tick_lag=max((r['native_tick']-r['tick'] for r in checks),default=None),submitted=0)
        return result

    sent,acks,observed = {},{},{}
    rotations = recoveries = 0
    skills = []
    generation = epoch = None
    for event in events:
        kind = event['kind']
        if kind=='match_start':
            generation = event['generation']
        elif kind=='bound':
            epoch = event['epoch']
        elif kind=='clock_recovered':
            if epoch!=event['epoch']:
                raise ValueError('Epoch changed during recovery')
            recoveries += 1
            generation = event['generation']
        elif kind=='sent':
            ident = event['id']
            if ident in sent or not epoch:
                raise ValueError('Duplicate or unbound submission')
            sent[ident] = (event,inputs[generation,event['tick']])
        elif kind=='native_ack':
            ident = event['id']
            if ident not in sent or ident in acks or event['epoch']!=epoch or event['ok']!=(event['result']=='submitted'):
                raise ValueError('Unexpected native reply')
            acks[ident] = event
        elif kind=='confirmed':
            ident = event['id']
            op,before = sent[ident]
            after = inputs[generation,event['tick']]
            ack = acks[ident]
            if (ident in observed or not ack['ok'] or op['action']!=event['action']
                    or not op['tick']<=ack['native_tick']<=event['tick']):
                raise ValueError('Unexpected confirmation')
            observed[ident] = op['card']
            req = op['request']
            if event['action']=='activate_ability':
                if req['source_entity']!=event['source']:
                    raise ValueError('Ability source mismatch')
                def carrier(state):
                    matches = [row for row in state['hero_runtime']['states']
                               if all(row[k]==req[k] for k in ('source_entity','source_card_id',
                                                              'ability_id','controller_slot'))]
                    return matches[0] if len(matches)==1 else None
                initial,final = carrier(before),carrier(after)
                if not initial or not initial['available']:
                    raise ValueError('Skill lacked a ready carrier')
                if final:
                    if (final['charges']!=initial['charges']-1 or
                            final['phase'] not in ('exhausted','active','cooldown')):
                        raise ValueError('No matching charge change')
                    skills.append(dict(card=op['card'],charges=[initial['charges'],final['charges']],
                                       phase=final['phase'],ack_tick=ack['native_tick'],confirmed_tick=event['tick']))
                else:
                    skills.append(dict(card=op['card'],charges=None,needs_transformation_review=True))
                continue
            slot = req['slot']
            if not rotation(before,after,slot) or before['deck'][before['hand'][slot]]!=op['card']:
                raise ValueError('Wrong card or queue transition')
            rotations += 1
            # Independently check the stationary building in the one-shot fixture.
            if start['limit']==1 and op['card']==27000002:
                existing = {u['uid'] for u in before['units']}
                new = [u for u in after['units'] if u['card_id']==op['card'] and
                       u['owner']==after['owner'] and u['uid'] not in existing]
                point = [new[0]['x'],new[0]['y']] if len(new)==1 else None
                result['placement'] = dict(card=op['card'],world_request=[req['x'],req['y']],observed=point,
                    frame_tick=op['tick'],ack_tick=ack['native_tick'],confirmed_tick=event['tick'],
                    evolution_progress=[next((v['progress'] for v in state['evolution_runtime']['slots']
                                              if v['card_id']==op['card']),None) for state in (before,after)])
    return dict(result,attempts=len(sent),receipts=dict(Counter(r['result'] for r in acks.values())),
                confirmed_by_card=dict(Counter(str(v) for v in observed.values())),rotations=rotations,
                actions=end['execution']['actions'],clock_recoveries=recoveries,skills=skills)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folders',type=Path,nargs='+')
    args = parser.parse_args()
    print(json.dumps(dict(schema='independent-training/1',runs=[audit(p) for p in args.folders]),indent=2))
