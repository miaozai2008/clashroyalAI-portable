from queue import Queue
from types import SimpleNamespace as S
import time

import pytest

from contracts import ActionKind, ActionV1, TargetKind
from hero_registry import HEROES, REGISTRY_SHA256
from native_channel.link import Link, HELLO, CAPS, REQUEST, RESULT
from native_channel.training import Driver, BoundObserver
from native_frames import NativeFrameDecoder
from tower_telemetry import TERMINAL_SCHEMA
from test_native_frames import packet
from test_generic_heroes import hero_frame
from test_hero_execution import spent


class Peer:
    def __init__(self):
        self.output = bytearray()
        self.calls = []
        self.result = None
        self.generation = 7
        self.corrupt = False
        self.closed = False

    def settimeout(self, seconds):
        pass

    def close(self):
        self.closed = True

    def sendall(self, data):
        if len(data)==16:
            self.mode,session = HELLO.unpack(data)
            self.output.extend(CAPS.pack(self.mode,session,b'0'*64,REGISTRY_SHA256.encode(),123,len(HEROES)))
            return
        fields = REQUEST.unpack(data)
        self.calls.append(fields)
        result = 2 if not fields[3] else (0 if self.mode==b'CRACT001' else 1)
        if self.result is not None:
            result = self.result
        self.output.extend(data + RESULT.pack(result,fields[4]+1,self.generation,0))
        if self.corrupt:
            self.output[8] ^= 1

    def recv(self,n):
        n = min(n,7)
        chunk = bytes(self.output[:n])
        del self.output[:n]
        return chunk


def setup_driver(execute=True,limit=0,skill_only=False):
    events = []
    peer = Peer()
    link = Link(peer,123,'0'*64,execute,lambda:False)
    reader = S(observations=Queue(),error=None,clock_for_frame=lambda f,r:dict(battle=f.meta['native_battle'],tick=f.tick))
    driver = Driver(link,reader,lambda kind,**d:events.append((kind,d)),HEROES,limit,skill_only=skill_only)
    return driver,peer,events


def sample(actor=0,tick=200,rotate=False):
    row = packet(actor,tick,'abc')
    row['generation'] = 1
    state = row['full_state']
    if rotate:
        state.update(hand=[4,1,2,3],cycle=[5,6,7,0])
    for key,schema in [('hero_loadout','firstlight-hero-loadout/1'),('evolution_runtime','firstlight-evolution/1')]:
        state[key]=dict(owner=actor,battle='abc',sample_tick=tick,schema=schema,slots=[])
    return NativeFrameDecoder().convert(row),row


def card(actor):
    return ActionV1(actor,ActionKind.PLAY_CARD,hand_slot=0,card_id=26000000,
                    target_kind=TargetKind.GRID,target_grid=(5,7),subcell_offset=(.123,-.2))


@pytest.mark.parametrize('actor',[0,1])
def test_precise_play_waits_for_full_rotation(actor):
    d,p,log = setup_driver(limit=1)
    f,row = sample(actor)
    now = time.monotonic()
    assert d.observe(f,row,now)
    d.decide([card(actor)],f,row,now)
    assert p.calls[-1][3:]==(153,200,actor,26000000,3,0,5623,7300,0,-1,0,0,0,7)
    assert d.executor.inflight.acknowledged
    assert not d.observe(*sample(actor,205),now)
    assert d.executor.inflight
    assert not d.observe(*sample(actor,210,True),now)
    assert not d.executor.busy
    assert [k for k,_ in log]==['bound','sent','native_ack','confirmed']
    assert d.finish()['actions']==dict(sent=1,accepted=1,hand_confirmed=1)


@pytest.mark.parametrize('evidence', ['projectile', 'barbarian'])
def test_hero_barrel_with_base_spell_id_resumes_after_verified_rotation(evidence):
    # 16.635.1 reports the equipped form in the loadout but the base ID
    # on both public objects. Neither object proves skill availability.
    d,peer,events = setup_driver()
    projectile = dict(uid=4000096, owner=1, card_id=28000015, name='BarbLogHeroProjectile',
                      data_type=10, data_id=656976220, x=14500, y=19420, terminal=0)

    def barrel_frame(tick, objects, units=()):
        _,row = sample(1,tick)
        state = row['full_state']
        state['deck'][1] = 28000015
        state['hero_loadout']['slots'] = [dict(deck_slot=1, base_card_id=28000015,
                                               card_id=203000107, spell='BarbLog_hero')]
        state['hero_runtime'] = dict(schema='firstlight-abilities/1', battle='abc', owner=1,
                                     frame_tick=tick, sample_tick=tick, states=[])
        state['public_objects'] = objects
        state['units'].extend(units)
        if tick < 1124:
            state.update(hand=[6,7,1,0], cycle=[2,5,4,3])
        else:
            state.update(hand=[6,7,2,0], cycle=[5,4,3,1])
        return NativeFrameDecoder().convert(row),row

    old = dict(projectile, uid=4000001)
    frame,row = barrel_frame(1099,[old])
    now = time.monotonic()
    assert d.observe(frame,row,now)
    action = ActionV1(1,ActionKind.PLAY_CARD,hand_slot=2,card_id=28000015,
                      target_kind=TargetKind.GRID,target_grid=(14,17),
                      metadata={'hero_form_card_id':203000107})
    d.decide([action],frame,row,now)
    assert d.executor.inflight.acknowledged
    invalid = [old, dict(projectile,uid=4000002,owner=0), dict(projectile,uid=4000003,terminal=1),
               dict(projectile,uid=4000004,data_id=123), dict(projectile,uid=4000005,name='BarbLogProjectile'),
               dict(projectile,uid=4000006,card_id=28000011)]
    if evidence == 'projectile':
        after = barrel_frame(1124,[projectile])
    else:
        assert not d.observe(*barrel_frame(1124,invalid),now)
        assert d.executor.inflight.hand_changed and not d.executor.inflight.hero_form_deployed
        unit = dict(uid=5000030, owner=1, card_id=28000015, name='BarbLogBarbarianHero',
                    data_type=34, data_id=1949692961, x=14473, y=13224, kind=0,
                    hp=933, max_hp=1145, shield=0)
        after = barrel_frame(1154,[],[unit])
    assert d.observe(*after,now)
    assert len(peer.calls)==2 and [k for k,_ in events]==['bound','sent','native_ack','confirmed']
    assert d.finish()['actions']==dict(sent=1,accepted=1,hand_confirmed=1,hero_form_confirmed=1)


def test_dry_inspection_and_policy_never_submit_or_confirm():
    d,p,log = setup_driver(False)
    f,row = sample()
    now = time.monotonic()
    assert d.observe(f,row,now)
    d.decide([card(0)],f,row,now)
    assert p.mode==b'CRCHK001'
    assert [k for k,_ in log]==['bound','validation','validation']
    assert not d.executor.busy and not d.attempts
    assert d.finish()['checks']==2


def test_three_explicit_rejections_pause_and_wait_never_plays():
    d,p,log=setup_driver()
    frame,row=sample()
    now=time.monotonic()
    d.observe(frame,row,now)
    d.decide([ActionV1(0,ActionKind.WAIT)],frame,row,now)
    assert len(p.calls)==1
    p.result=8
    for _ in range(4):
        d.decide([card(0)],frame,row,now)
    assert len(p.calls)==4 and d.executor.halted
    assert d.finish()['actions']==dict(sent=3,rejected=3)
    assert log[-1][0]=='paused'


def test_stale_clock_and_pending_new_frame_block_play():
    d,p,_=setup_driver()
    f,row=sample()
    now=time.monotonic()
    d.observe(f,row,now)
    d.reader.observations.put(row)
    d.decide([card(0)],f,row,now)
    d.reader.observations.get()
    d.reader.clock_for_frame=lambda *_:None
    d.decide([card(0)],f,row,now)
    assert len(p.calls)==1 and not d.executor.busy


def test_wrong_process_and_stop_reject_handshake():
    with pytest.raises(ConnectionError,match='identity'):
        Link(Peer(),1,'0'*64,False,lambda:False)
    peer=Peer()
    with pytest.raises(ConnectionError,match='stopped'):
        Link(peer,123,'0'*64,True,lambda:True)
    assert peer.closed


@pytest.mark.parametrize('end',['generation','terminal','inactive'])
def test_independent_observer_finishes_before_another_action(end):
    d,p,events=setup_driver()
    observer=BoundObserver(None,lambda k,**data:events.append((k,data)),lambda _:None,driver=d)
    _,row=sample(tick=50)
    observer.receive(row,time.monotonic())
    if end=='terminal':
        message=dict(generation=1,kind='battle_terminal',schema=TERMINAL_SCHEMA,
                     tick=55,world_result_raw=1,winner=1)
    elif end=='generation':
        message=dict(row,generation=2,tick=100)
    else:
        message=dict(generation=1,active=False)
    observer.receive(message,time.monotonic())
    assert observer.match is None and len(observer.matches)==1 and not p.calls
    assert events[-1][0]=='match_end'
    if end=='terminal':
        assert observer.matches[0]['terminal']['winner']==1
    else:
        assert observer.matches[0]['terminal'] is None


@pytest.mark.parametrize('change',['none','epoch','seat','battle','deck','late','deep'])
def test_short_reader_rollback_requires_live_rebind_and_never_resends(change):
    d,p,log=setup_driver(limit=1)
    observer=BoundObserver(None,d.record,lambda _:None,driver=d)
    now=time.monotonic()
    observer.receive(sample(tick=50)[1],now)
    observer.next_decision=1000
    frame,row=sample(tick=645)
    observer.receive(row,now)
    d.decide([card(0)],frame,row,now)
    observer.receive(sample(tick=665)[1],now)
    error=dict(row,generation=2,tick=659,full_state_error='snapshot_changed')
    del error['full_state']
    observer.receive(error,now)
    assert d.executor.inflight and len(p.calls)==2
    _,fresh=sample(tick=668,rotate=True)
    fresh['generation']=2
    if change=='epoch':
        p.generation+=1
        with pytest.raises(ConnectionError,match='Native battle changed'):
            observer.receive(fresh,now)
        assert d.executor.inflight
        return
    if change=='seat':fresh['full_state']['owner']=1
    if change=='battle':fresh['battle']='def'
    if change=='deck':fresh['full_state']['deck'].reverse()
    if change=='late':now+=1
    if change=='deep':fresh['tick']=620
    observer.receive(fresh,now)
    if change=='none':
        assert [v[3] for v in p.calls]==[0,153,0]
        assert observer.generation==2 and d.executor.stats['hand_confirmed']==1
        assert [k for k,_ in log].count('clock_recovered')==1
    else:
        assert len(p.calls)==2 and observer.matches[0]['end_reason']=='battle_changed'
        assert not d.executor.stats['hand_confirmed']


@pytest.mark.parametrize('error',['mode','generation','echo','cancel','battle','wrong_cycle','timeout'])
def test_malformed_or_uncertain_outcome_cannot_confirm_or_retry(error):
    d,p,log = setup_driver()
    f,row = sample()
    now = time.monotonic()
    d.observe(f,row,now)
    if error=='mode': p.result=1
    if error=='generation': p.generation=8
    if error=='echo': p.corrupt=True
    if error=='cancel': d.link.stopped=lambda:True
    if error=='battle': row['generation']=2
    with pytest.raises(ConnectionError):
        d.observe(f,row,now)
        d.decide([card(0)],f,row,now)
        f2,r2 = sample(0,205,True)
        if error=='wrong_cycle': r2['full_state']['cycle']=[6,5,7,0]
        if error=='timeout': d.executor.inflight.sent_at-=4
        d.observe(f2,r2,now)
    assert len(p.calls)<=2 and 'confirmed' not in [k for k,_ in log]


@pytest.mark.parametrize('cid',sorted(HEROES))
@pytest.mark.parametrize('single',[True,False])
@pytest.mark.parametrize('actor',[0,1])
def test_hero_transport_requires_same_source_charge_change(cid,single,actor):
    d,p,log = setup_driver(limit=int(single),skill_only=single)
    f = hero_frame(cid,actor)
    f.meta['mode']=4
    deck = f.players[actor].deck
    if deck[0] in deck[1:]:
        deck[deck.index(deck[0],1)]='Knight'
        f.players[actor].hand=deck[:4]
        f.players[actor].next_card=deck[4]
    f.meta['native_battle']='abc'
    f.meta['hero_runtime']['battle']='abc'
    _,row = sample(actor)
    for key in ('hero_loadout','evolution_runtime'):
        f.meta.setdefault(key,row['full_state'][key])['battle']='abc'
    now = time.monotonic()
    d.observe(f,row,now)
    action=ActionV1(actor,ActionKind.ACTIVATE_ABILITY,source_entity=5000006,ability_id=HEROES[cid].ability_id)
    if not single:
        d.decide([action],f,row,now)
    assert p.calls[-1][3:]==(189,200,actor,cid,1,0,0,0,0,0,5000006,0,1,7)
    assert d.executor.inflight.acknowledged
    later=spent(f)
    later.meta['evolution_runtime']['sample_tick']=later.tick
    d.observe(later,row,now)
    assert log[-1][0]=='confirmed' and d.executor.stats['ability_confirmed']==1
    assert len(p.calls)==2


def test_skill_only_cannot_send_a_card():
    d,p,_=setup_driver(limit=1,skill_only=True)
    f,row=sample()
    now=time.monotonic()
    assert not d.observe(f,row,now)
    with pytest.raises(ValueError,match='disabled'):
        d.decide([card(0)],f,row,now)
    assert len(p.calls)==1


@pytest.mark.parametrize('mode',[None,3,0,5,'4',4.0,False])
def test_non_player_never_opens_or_consumes_a_match(mode):
    d,p,events=setup_driver()
    observer=BoundObserver(None,d.record,lambda _:None,driver=d)
    now=time.monotonic()
    # Even an own replay can have a complete hand and a matching seat.
    frame,view=sample()
    view['full_state']['mode']=frame.meta['mode']=mode
    observer.receive(view,now)
    observer.receive(dict(view,tick=12),now)
    observer.receive(dict(generation=1,kind='battle_terminal',schema=TERMINAL_SCHEMA,
                          tick=230,world_result_raw=1,winner=1),now)
    observer.receive(dict(generation=1,active=False),now)
    assert observer.match is None and not observer.matches and not p.calls
    assert [e[0] for e in events]==['waiting_for_player']
    assert not d.observe(frame,view,now)
    with pytest.raises(ConnectionError,match='player mode'):
        d.link.exchange(frame)
    observer.receive(sample(tick=5)[1],now)  # cannot reopen the rejected generation
    assert observer.match is None
    observer.receive(dict(sample(tick=5)[1],generation=2),now)
    assert observer.match['number']==1 and not observer.waiting_for_player


def test_spectating_and_scrubbing_do_not_bind_until_live_opening():
    d,p,events=setup_driver(skill_only=True,limit=1)
    observer=BoundObserver(None,d.record,lambda _:None,driver=d)
    now=time.monotonic()
    for mode,reason in [(3,'mode'),(4,'no_local_seat'),(4,'late_join'),(3,'mode')]:
        observer.receive(dict(kind='view_mode',mode=mode,active=False,reason=reason,generation=0),now)
    observer.receive(dict(active=True,full_state_error='own_resource',generation=1,tick=1),now)
    assert not observer.matches and observer.match is None and not p.calls
    observer.receive(sample(tick=5)[1],now)
    observer.receive(sample(tick=95)[1],now)
    assert [call[3] for call in p.calls]==[0]
    assert observer.match['frames']==2
    assert not any(k in ('decision','sent','validation') for k,_ in events)


def test_session_renewal_only_before_first_request(monkeypatch):
    d,p,_=setup_driver()
    d.link.endpoint=('127.0.0.1',123)
    d.link.apk='test'
    d.link.engine='0'*64
    new=Peer()
    new.setsockopt=lambda *args:None
    monkeypatch.setattr('native_channel.link.socket.create_connection',lambda *a,**kw:new)
    link=d.link.renew_unbound()
    assert p.closed and not p.calls and not new.calls
    link.exchange(sample()[0])
    with pytest.raises(ConnectionError,match='unused'):
        link.renew_unbound()
