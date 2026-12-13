from copy import deepcopy
import pytest

from contracts import ActionKind, ActionV1, UnsupportedFrame
from execution import Executor
from hero_execution import SCHEMA
from hero_registry import HEROES
from royaleviser.model import Frame, Names, Player, Unit

ABILITY = HEROES[26000093].ability_id


def prince_frame(actor=0, tick=200, battle='hero-battle'):
    spec = HEROES[26000093]
    deck = [spec.name, 'Archer', 'Giant', 'Fireball', 'Goblins', 'SpearGoblins', 'Bomber', 'Skeletons']
    players = []
    for owner in (0, 1):
        own = owner == actor
        players.append(Player(
            team=owner,
            elixir_milli=8000 if own else 0,
            elixir_known=own,
            hand=deck[:4] if own else ['?'] * 4,
            hand_known=own,
            next_card=deck[4] if own else None,
            cycle=deck[5:] if own else [],
            deck=deck if own else [],
            deck_known=own,
            crowns=0,
            tower_hp=[4824, 3052, 3052],
            tower_max_hp=[4824, 3052, 3052],
            king_active=None,
        ))
    prince = Unit(
        5000006, actor, 0, spec.source, 9000, 16000, 700, 700, 0, False, 0, 0, None, [], None, None,
        {'card_id': spec.card_id, 'data_id': spec.source_gid, 'data_type': 34, 'shield': 0},
    )
    towers = [
        Unit(5000000, 0, 2, 'KingTower', 9000, 3000, 4824, 4824, 0, False, 0, 0, None, [], None, None,
             {'card_id': -1, 'data_id': 35000000, 'data_type': 35, 'shield': 0}),
        Unit(5000001, 0, 3, 'PrincessTower', 3500, 6500, 3052, 3052, 0, False, 0, 0, None, [], None, None,
             {'card_id': -1, 'data_id': 35000001, 'data_type': 35, 'shield': 0}),
        Unit(5000002, 0, 3, 'PrincessTower', 14500, 6500, 3052, 3052, 0, False, 0, 0, None, [], None, None,
             {'card_id': -1, 'data_id': 35000001, 'data_type': 35, 'shield': 0}),
        Unit(5000003, 1, 2, 'KingTower', 9000, 29000, 4824, 4824, 0, False, 0, 0, None, [], None, None,
             {'card_id': -1, 'data_id': 35000000, 'data_type': 35, 'shield': 0}),
        Unit(5000004, 1, 3, 'PrincessTower', 14500, 25500, 3052, 3052, 0, False, 0, 0, None, [], None, None,
             {'card_id': -1, 'data_id': 35000001, 'data_type': 35, 'shield': 0}),
        Unit(5000005, 1, 3, 'PrincessTower', 3500, 25500, 3052, 3052, 0, False, 0, 0, None, [], None, None,
             {'card_id': -1, 'data_id': 35000001, 'data_type': 35, 'shield': 0}),
    ]
    hero_rt = {
        'schema': SCHEMA,
        'battle': battle,
        'owner': actor,
        'frame_tick': tick,
        'sample_tick': tick,
        'states': [{
            'source_entity': 5000006,
            'source_card_id': 26000093,
            'ability_id': ABILITY,
            'controller_slot': 0,
            'elixir_cost': 3,
            'charges': 1,
            'remaining_cooldown_ms': 0,
            'phase': 'ready',
            'available': True,
        }],
    }
    return Frame(
        tick=tick, tick_ms=50, units_per_tile=1000,
        players=players, units=[prince, *towers], spells=[],
        overtime=False, game_over=False, winner=-1, crowns=[0, 0],
        meta={'source': 'firstlight-native', 'local_team': actor, 'native_battle': battle, 'hero_runtime': hero_rt},
    )


def skill(actor=0):
    return ActionV1(owner=actor,kind=ActionKind.ACTIVATE_ABILITY,
                    source_entity=5000006,ability_id=ABILITY)


def sent(actor=0):
    frame=prince_frame(actor)
    executor=Executor(actor,Names.live(),ability_session=123)
    executor.plan([skill(actor)],frame,0)
    plan=executor.ready(frame,0,0)
    ident,request=executor.sent(plan,frame,0)
    return executor,frame,{'name':'ability_result','id':ident,'session':123,'ok':True,**request}


def spent(frame):
    frame=deepcopy(frame);frame.tick+=5
    state=frame.meta['hero_runtime'];state['frame_tick']=state['sample_tick']=frame.tick
    if 'hero_loadout' in frame.meta: frame.meta['hero_loadout']['sample_tick']=frame.tick
    state['states'][0].update(charges=0,available=False,phase='exhausted')
    return frame


def test_skill_requires_native_negotiation():
    with pytest.raises(UnsupportedFrame,match='negotiated'):
        Executor(0,Names.live()).plan([skill()],prince_frame(),0)


@pytest.mark.parametrize('actor',[0,1])
@pytest.mark.parametrize('ack_first',[True,False])
def test_skill_requires_native_ack_and_same_entity_charge_transition(actor,ack_first):
    executor,frame,event=sent(actor)
    assert event['source_entity']==5000006 and event['source_card_id']==26000093
    assert 'slot' not in event
    if ack_first:
        executor.acknowledge(event);assert executor.busy
        executor.observe(spent(frame),.5)
    else:
        executor.observe(spent(frame),.5);assert executor.busy
        executor.acknowledge(event)
    assert not executor.busy and executor.stats['ability_confirmed']==1
    assert executor.stats['hand_confirmed']==0


def test_hand_rotation_does_not_confirm_an_ability():
    executor,frame,event=sent()
    frame.players[0].hand[0]='Knight'
    executor.acknowledge(event);executor.observe(frame,.5)
    assert executor.busy and not executor.stats['ability_confirmed']
    executor.observe(frame,3.1)
    assert not executor.busy and executor.stats['unconfirmed_timeout']==1


@pytest.mark.parametrize('change',[
    {'name':'play_result'},{'session':456},{'source_entity':5000007},
    {'battle':'old-battle'},{'controller_slot':1},{'ability_id':'other'},
])
def test_mismatched_ability_ack_is_ignored(change):
    executor,frame,event=sent();event.update(change)
    executor.acknowledge(event);executor.observe(spent(frame),.5)
    assert executor.busy and executor.stats['accepted']==0


@pytest.mark.parametrize('change',['dead','spent','battle','controller','cost','unknown'])
def test_queued_skill_revalidates_source_controller_cost_and_match(change):
    frame=prince_frame();executor=Executor(0,Names.live(),ability_session=123)
    executor.plan([skill()],frame,0)
    row=frame.meta['hero_runtime']['states'][0]
    if change=='dead':frame.units[0].hp=0
    if change=='spent':row.update(charges=0,available=False,phase='exhausted')
    if change=='battle':frame.meta['native_battle']=frame.meta['hero_runtime']['battle']='new-battle'
    if change=='controller':row['controller_slot']=1
    if change=='cost':row['elixir_cost']=4
    if change=='unknown':row['available']=None
    assert executor.ready(frame,0,.1) is None
    assert executor.dropped['ability_state_changed']==1


def test_dead_source_is_not_confirmed_from_guard_or_missing_telemetry():
    executor,frame,event=sent();executor.acknowledge(event)
    frame.units=frame.units[1:]
    executor.observe(frame,.5)
    assert executor.busy and not executor.stats['ability_confirmed']


def test_unknown_hero_state_also_blocks_queued_card_dispatch():
    from hero_execution import validate_hero_frame
    from tower_telemetry import TelemetryUnavailable
    frame=prince_frame();validate_hero_frame(frame,0)
    frame.meta['hero_runtime']['states'][0].update(phase='unknown',available=None)
    with pytest.raises(TelemetryUnavailable):validate_hero_frame(frame,0)


