from types import SimpleNamespace as S
from dataclasses import replace
import pytest
from royaleviser.model import Names
from contracts import ActionV1,ActionKind,TargetKind
from execution import Executor


def frame(tick=100,hand=None,elixir=10000):
    return S(tick=tick,game_over=False,players=[S(hand=hand or ['Knight','Archer','Giant','Fireball'],
        hand_known=True,elixir_known=True,elixir_milli=elixir)])


def action(slot=0,offset=1,card=26000000):
    return ActionV1(owner=0,kind=ActionKind.PLAY_CARD,hand_slot=slot,card_id=card,
        target_kind=TargetKind.GRID,target_grid=(9,8),execute_offset_ticks=offset)


def test_delay_uses_new_frame_and_never_replays_an_early_action():
    e=Executor(0,Names.live()); f=frame()
    e.plan([action(offset=10)],f,0)
    assert e.ready(f,0,.1) is None
    new=frame(110)
    p=e.ready(new,.5,.5); pid,request=e.sent(p,new,.5)
    assert pid==1 and request['tick']==110
    assert e.ready(new,.5,.6) is None


def test_requires_ack_and_hand_rotation_in_either_order():
    for ack_first in (True,False):
        e=Executor(0,Names.live()); f=frame(); e.plan([action(offset=0)],f,0)
        p=e.ready(f,0,0); pid,_=e.sent(p,f,0)
        changed=frame(110,['MiniPekka','Archer','Giant','Fireball'])
        if ack_first:
            e.acknowledge({'id':pid,'ok':True}); assert e.busy
            e.observe(changed,.5)
        else:
            e.observe(changed,.5); assert e.busy
            e.acknowledge({'id':pid,'ok':True})
        assert not e.busy and e.stats['hand_confirmed']==1


def test_stale_capture_and_changed_hand_never_send():
    e=Executor(0,Names.live()); e.plan([action(offset=0)],frame(),0)
    assert e.ready(frame(),0,1.6) is None
    assert e.ready(frame(110,['MiniPekka','Archer','Giant','Fireball']),.5,.5) is None
    assert e.dropped['hand_changed']==1


def test_insufficient_elixir_waits_then_expires_without_retries():
    e=Executor(0,Names.live()); e.plan([action(offset=0)],frame(),0)
    assert e.ready(frame(110,elixir=0),.5,.5) is None
    assert e.ready(frame(150),2,2.1) is None
    assert e.dropped['expired']==1


def test_three_rejections_halt_the_match():
    e=Executor(0,Names.live())
    for i in range(3):
        f=frame(100+i*10); e.plan([action(offset=0)],f,i*.2)
        p=e.ready(f,i*.2,i*.2); pid,_=e.sent(p,f,i*.2)
        e.acknowledge({'id':pid,'ok':False})
    assert e.halted and e.stats['rejected']==3


def test_end_of_match_cancels_pending_micro_actions():
    e=Executor(0,Names.live()); f=frame()
    e.plan([action(),action(slot=1,card=26000001,offset=5)],f,0)
    f.game_over=True; e.observe(f,.1)
    assert not e.busy and e.dropped['game_over']==2


def test_duplicate_reply_does_not_count_as_another_success():
    e=Executor(0,Names.live()); f=frame(); e.plan([action(offset=0)],f,0)
    p=e.ready(f,0,0); pid,_=e.sent(p,f,0)
    e.acknowledge({'id':pid,'ok':True}); e.acknowledge({'id':pid,'ok':True})
    assert e.stats['accepted']==1


def test_second_seat_uses_its_own_hand_and_does_not_flip_native_coordinates():
    e=Executor(1,Names.live()); f=frame(); f.players.insert(0,S(hand=['?']*4))
    a=replace(action(offset=0),owner=1)
    e.plan([a],f,0); p=e.ready(f,0,0)
    _,request=e.sent(p,f,0)
    assert request['slot']==0 and request['x']==9500 and request['y']==8500


def test_native_clock_dispatches_at_due_tick_without_waiting_for_full_frame():
    f=frame(); e=Executor(0,Names.live()); e.plan([action(offset=3)],f,0)
    assert e.ready(f,0,.1,clock_tick=102) is None
    assert e.ready(f,0,.15) is None  # Legacy gate still waits for tick 110's full frame.
    p=e.ready(f,0,.15,clock_tick=103)
    pid,request=e.sent(p,f,.15,clock_tick=103)
    assert request['tick']==103 and e.inflight.sent_tick==103
    assert e.ready(f,0,.16,clock_tick=104) is None
    e.acknowledge({'id':pid,'ok':True})
    assert e.busy  # A fast clock never bypasses hand rotation confirmation.


@pytest.mark.parametrize('clock',[99,115])
def test_native_clock_rejects_rollback_or_excessive_frame_lead(clock):
    f=frame(); e=Executor(0,Names.live()); e.plan([action(offset=0)],f,0)
    assert e.ready(f,0,.1,clock_tick=clock) is None


def test_fast_clock_does_not_estimate_elixir_or_bypass_hand_identity():
    f=frame(elixir=0); e=Executor(0,Names.live()); e.plan([action(offset=1)],f,0)
    assert e.ready(f,0,.3,clock_tick=106) is None
    f=frame(hand=['MiniPekka','Archer','Giant','Fireball'])
    assert e.ready(f,0,.3,clock_tick=106) is None
    assert e.dropped['hand_changed']==1
