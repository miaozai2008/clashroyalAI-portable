"""Exercise the real runner with a simulated reader and fragmented native replies."""
from contextlib import contextmanager
import json
from queue import Empty
from types import SimpleNamespace as S
import time

import pytest
import observe_online
from native_channel import training
from native_channel.link import Link
from test_independent_channel import Peer, card, sample
from tools.audit_independent import audit
from tower_telemetry import TERMINAL_SCHEMA


@pytest.mark.parametrize('once,leave',[(True,False),(False,False),(False,True)])
def test_two_matches_with_spectator_and_old_packets_in_between(tmp_path,monkeypatch,once,leave,capsys):
    real = training.get_config()
    cfg = S(profile=real.profile,root=real.root,path=lambda key:tmp_path,
            raw={'device':{'lock_port':0}})
    def frame(gen,tick,rotate=False):
        row = dict(sample(gen-1,tick,rotate)[1],generation=gen,kind='tower_runtime',mode=4)
        for unit in row['full_state']['units']:
            if unit['owner'] == 1 and unit['kind'] == 3:
                unit['name'] = 'Cannoneer'
        return row
    def terminal(gen):
        return dict(kind='battle_terminal',schema=TERMINAL_SCHEMA,generation=gen,
                    tick=150,world_result_raw=0,winner=0)
    # The game can reuse its battle address. Switch seats and native epochs.
    rows = iter([frame(1,4),frame(1,95),frame(1,100,True),
                 dict(active=False,generation=1) if leave else terminal(1),
                 terminal(1),frame(1,4),dict(kind='view_mode',generation=1,active=False,mode=3),
                 dict(kind='view_mode',generation=1,active=False,mode=4,reason='no_local_seat'),
                 frame(2,3),terminal(1),frame(2,95),frame(2,100,True),terminal(2)])
    peers = []
    def peer(*args,**kwargs):
        obj = Peer()
        obj.setsockopt = lambda *args:None
        obj.generation = len(peers)+7
        peers.append(obj)
        return obj
    @contextmanager
    def connection(cfg,build,execute,stopped):
        link=Link(peer(),123,'0'*64,execute,stopped)
        link.endpoint,link.engine,link.apk=('127.0.0.1',123),'0'*64,'test'
        yield link

    class Reader:
        game_pid=123
        error=None
        def __init__(self,path,**kwargs):
            self.path=path
            self.observations=self
        def get(self,timeout):
            row=next(rows,None)
            if row is None:
                (tmp_path/'stop.request').touch()
                raise Empty
            if row.get('generation')==2 and row.get('tick')==3:
                assert len(json.loads(self.path.with_name('summary.json').read_text()))==1
            with self.path.open('a',encoding='utf8') as stream:
                print(json.dumps(row),file=stream)
            return time.monotonic(),row
        def empty(self):return True
        def start(self):pass
        def close(self):pass
        def clock_for_frame(self,f,r):return dict(battle=f.meta['native_battle'],tick=f.tick)

    ended=[]
    class Policy:
        deck=()
        def __init__(self,loaded,actor,**kwargs):
            self.actor=actor
            self.session=S(end_episode=lambda:ended.append(actor))
        def observe_public_combat(self,frame):pass
        def step(self,frame):
            return S(decoded=S(actions=[card(self.actor)] if frame.tick==95 else []))

    monkeypatch.setattr(training,'load_policy_checkpoint',lambda *args,**kwargs:object())
    monkeypatch.setattr(training,'NativeTowerReader',Reader)
    monkeypatch.setattr(training,'connection',connection)
    monkeypatch.setattr(training.socket,'create_connection',peer)
    monkeypatch.setattr(observe_online,'CrRlPolicy',Policy)
    training.run(cfg,tmp_path,True,0,None,once=once)
    folder=next(tmp_path.glob('independent-*'))
    matches=json.loads((folder/'summary.json').read_text())
    assert ended==([0] if once else [0,1])
    assert [m['number'] for m in matches]==list(range(1,len(ended)+1))
    assert [m['actor'] for m in matches]==ended
    assert all(m['execution']['actions']['hand_confirmed']==1 for m in matches)
    output = capsys.readouterr().out
    towers = [line for line in output.splitlines() if line.startswith('Your towers:')]
    assert towers == ['Your towers: King Tower | Tower Princess x2',
                      'Your towers: King Tower | Cannoneer x2'][:len(ended)]
    decks = [line for line in output.splitlines() if line.startswith('Your deck:')]
    assert len(decks) == len(ended)
    assert all(line.startswith('Your deck: Knight | Archers | Giant | Fireball | ')
               and len(line.split(' | ')) == 8 for line in decks)
    assert output.isascii()
    assert all(p.closed for p in peers)
    assert [[c[3] for c in p.calls] for p in peers]==([[0,153]] if once else [[0,153],[0,153],[]])
    report=audit(folder)
    if not once:
        assert [m['rotations'] for m in report['matches']]==[1,1]
        assert peers[0].calls[0][0]!=peers[1].calls[0][0]
    else:
        assert report['rotations']==1
