from copy import deepcopy

import pytest

from contracts import ActionKind, ActionV1, TargetKind, UnsupportedFrame
from cr_rl_adapter import CrRlPolicy
from execution import Executor
from hero_registry import HEROES, source_spec
from hero_execution import own_hero_state, validate_hero_frame
from native_frames import redact_frame
from royaleviser.model import Names
from test_cr_rl_adapter import loaded_crrl
from test_generic_heroes import hero_frame
from tower_telemetry import TelemetryUnavailable


def advance(frame, tick):
    frame = deepcopy(frame)
    frame.tick = tick
    frame.meta['hero_runtime'].update(frame_tick=tick, sample_tick=tick)
    if 'hero_loadout' in frame.meta:
        frame.meta['hero_loadout']['sample_tick'] = tick
    return frame


def skill(frame, spec):
    return ActionV1(owner=0, kind=ActionKind.ACTIVATE_ABILITY, card_id=spec.card_id,
                    source_entity=frame.units[0].uid, ability_id=spec.ability_id)


def send_skill(executor, frame, spec, now):
    executor.plan([skill(frame,spec)],frame,now)
    plan=executor.ready(frame,now,now)
    ident,request=executor.sent(plan,frame,now)
    executor.acknowledge({'name':'ability_result','id':ident,'session':123,'ok':True,**request})
    return request


def test_two_charge_skill_checks_exact_charge_and_confirms_one_decrement():
    spec=HEROES[26000103]
    frame=hero_frame(spec.card_id)
    frame.meta['hero_runtime']['states'][0]['charges']=2
    executor=Executor(0,Names.live(),ability_session=123,ability_cards=[spec.card_id])
    executor.plan([skill(frame,spec)],frame,0)
    changed=advance(frame,205)
    changed.meta['hero_runtime']['states'][0]['charges']=1
    assert executor.ready(changed,.25,.25) is None
    assert executor.dropped['ability_state_changed']==1

    request=send_skill(executor,frame,spec,0)
    assert request['expected_charges']==2
    after=advance(frame,205)
    after.meta['hero_runtime']['states'][0].update(charges=1,phase='cooldown',
        available=False,remaining_cooldown_ms=3000)
    executor.observe(after,.25)
    assert executor.stats['ability_confirmed']==1 and not executor.busy
    next_ready=advance(after,270)
    next_ready.meta['hero_runtime']['states'][0].update(phase='ready',
        available=True,remaining_cooldown_ms=0)
    assert send_skill(executor,next_ready,spec,3.5)['expected_charges']==1
    spent=advance(next_ready,275)
    spent.meta['hero_runtime']['states'][0].update(charges=0,phase='exhausted',available=False)
    executor.observe(spent,3.75)
    assert executor.stats['ability_confirmed']==2


def test_barrel_deployment_verifies_projectile_from_this_play():
    spec=HEROES[203000107]
    frame=hero_frame(spec.card_id)
    frame.units.pop(0)
    frame.meta['hero_runtime']['states'].clear()
    projectile='BarbLogHeroProjectile'
    already_visible=dict(uid=4000000,name=projectile,owner=0,card_id=spec.card_id,
                         data_id=spec.characters[projectile],data_type=10)
    frame.meta['public_objects']=[already_visible]
    action=ActionV1(owner=0,kind=ActionKind.PLAY_CARD,card_id=spec.base_card_id,
        hand_slot=0,target_kind=TargetKind.GRID,target_grid=(9,8),
        metadata={'hero_form_card_id':spec.card_id})
    executor=Executor(0,Names.live(),ability_session=123,ability_cards=[spec.card_id])
    executor.plan([action],frame,0)
    ident,_=executor.sent(executor.ready(frame,0,0),frame,0)
    executor.acknowledge({'name':'play_result','id':ident,'ok':True})
    rotated=advance(frame,205)
    rotated.players[0].hand[0]='Goblins'
    rotated.meta['public_objects'].append(already_visible|{'uid':4000001,'owner':1})
    executor.observe(rotated,.25)
    assert executor.busy
    rotated.meta['public_objects'].append(already_visible|{'uid':4000002})
    executor.observe(rotated,.25)
    assert executor.stats['hero_form_confirmed']==1 and not executor.busy


def test_tomb_queen_must_replace_the_same_live_carrier():
    spec=HEROES[203000088]
    frame=hero_frame(spec.card_id)
    executor=Executor(0,Names.live(),ability_session=123,ability_cards=[spec.card_id])
    request=send_skill(executor,frame,spec,0)
    after=advance(frame,205)
    after.meta['hero_runtime']['states'].clear()
    unit=after.units[0]
    unit.name=spec.transformed_successor
    unit.extra['data_id']=spec.characters[unit.name]
    unit.uid+=1
    executor.observe(after,.25)
    assert executor.busy
    unit.uid=request['source_entity']
    executor.observe(after,.25)
    assert executor.stats['ability_confirmed']==1 and not executor.busy


def test_changed_unit_data_preserves_registered_ability_carrier_identity():
    for cid in (203000017,203000027,203000076):
        spec=HEROES[cid]
        name,=spec.source_variants
        assert source_spec(cid,name,spec.characters[name],34)==spec
        assert source_spec(cid,name,spec.source_gid,34) is None


def test_goblin_flag_spawn_is_a_model_unit_but_never_an_ability_source(loaded_crrl):
    from cr_ai.env import tables

    spec = HEROES[203000002]
    frame = hero_frame(spec.card_id)
    unit = frame.units[0]
    unit.name = 'Goblin_dummy'
    unit.extra['data_id'] = spec.characters[unit.name]
    frame.meta['hero_runtime']['states'].clear()
    policy = CrRlPolicy(loaded_crrl, 0, hero_cards=(spec.card_id,))
    assert policy.step(frame) is not None
    units, *_ = policy._build_units_and_statuses(frame, {})
    assert tables.unit_vocab()[unit.name] in units['uid']
    assert source_spec(spec.card_id, unit.name, unit.extra['data_id'], 34) is None
    unit.extra['data_id'] += 1
    with pytest.raises(UnsupportedFrame, match=unit.name):
        policy.step(frame)


def test_same_card_redeployment_keeps_the_previous_unit_and_one_skill_candidate(loaded_crrl):
    spec = HEROES[203000034]
    frame = hero_frame(spec.card_id)
    previous = deepcopy(frame.units[0])
    previous.uid = 5000041
    frame.units.append(previous)
    carrier = frame.units[0]
    carrier.uid = 5000056
    runtime = frame.meta['hero_runtime']
    runtime['states'][0].update(source_entity=carrier.uid, elixir_cost=2)
    runtime['non_carriers'] = [{'source_entity': previous.uid, 'source_card_id': spec.card_id,
                                'controller_source_entity': carrier.uid}]
    validate_hero_frame(frame, 0)
    assert redact_frame(frame, 0)['meta']['hero_runtime']['non_carriers'] == runtime['non_carriers']

    policy = CrRlPolicy(loaded_crrl, 0, hero_cards=(spec.card_id,))
    assert policy.step(frame) is not None
    rows, by_entity = policy._collect_own_abilities(frame)
    assert len(rows) == 1 and by_entity == {carrier.uid: (True, 2)}
    units, *_ = policy._build_units_and_statuses(frame, by_entity)
    assert set(units['oid']) >= {previous.uid, carrier.uid}
    assert own_hero_state(frame, 0, carrier.uid, ready=True)['source_card_id'] == spec.card_id
    with pytest.raises(TelemetryUnavailable):
        own_hero_state(frame, 0, previous.uid, ready=True)

    runtime['non_carriers'][0]['controller_source_entity'] = previous.uid
    with pytest.raises(TelemetryUnavailable):
        validate_hero_frame(frame, 0)
    runtime.pop('non_carriers')
    with pytest.raises(TelemetryUnavailable):
        validate_hero_frame(frame, 0)


def redeploy(frame, uid):
    frame = advance(frame, frame.tick + 5)
    row, = frame.meta['hero_runtime']['states']
    unit = deepcopy(frame.units[0])
    unit.uid = uid
    older = frame.meta['hero_runtime'].setdefault('non_carriers', [])
    older.append(dict(source_entity=row['source_entity'], source_card_id=row['source_card_id']))
    for old in older:
        old['controller_source_entity'] = uid
    frame.units.insert(0, unit)
    row['source_entity'] = uid
    return frame


@pytest.mark.parametrize('cid', sorted(HEROES))
@pytest.mark.parametrize('actor', [0, 1])
def test_three_deployments_use_only_native_binding_independent_of_uid_or_order(cid, actor):
    frame = redeploy(redeploy(hero_frame(cid, actor), 5000100), 5000060)
    frame.units.reverse()
    assert set(validate_hero_frame(frame, actor)) == {5000060}
    assert own_hero_state(frame, actor, 5000060, ready=True)['source_card_id'] == cid
    for old in (5000006, 5000100):
        with pytest.raises(TelemetryUnavailable):
            own_hero_state(frame, actor, old, ready=True)


def test_handoff_invalidates_queued_skill_and_cannot_confirm_old_ack():
    spec = HEROES[203000000]
    before = hero_frame(spec.card_id)
    after = redeploy(before, 5000099)
    executor = Executor(0, Names.live(), ability_session=123, ability_cards=[spec.card_id])
    executor.plan([skill(before,spec)], before, 0)
    assert executor.ready(after, .25, .25) is None
    assert executor.dropped['ability_state_changed'] == 1
    send_skill(executor, before, spec, 0)
    after.meta['hero_runtime']['states'][0].update(charges=0, available=False, phase='exhausted')
    executor.observe(after, .25)
    assert executor.busy and not executor.stats['ability_confirmed']


def test_newest_dies_first_no_skill_reversion_or_lost_model_unit(loaded_crrl):
    spec = HEROES[203000000]
    frame = redeploy(hero_frame(spec.card_id), 5000099)
    policy = CrRlPolicy(loaded_crrl, 0, hero_cards=(spec.card_id,))
    assert policy.step(frame) is not None
    frame = advance(frame, frame.tick + 5)
    rt = frame.meta['hero_runtime']
    rt['states'].clear()
    old, = rt['non_carriers']
    old['superseded_by'] = old.pop('controller_source_entity')
    with pytest.raises(TelemetryUnavailable):
        validate_hero_frame(frame, 0)  # newest still alive
    frame.units.pop(0)
    assert validate_hero_frame(frame, 0) == {}
    assert redact_frame(frame, 0)['meta']['hero_runtime']['non_carriers'] == [old]
    assert policy.step(frame) is not None
    assert policy._collect_own_abilities(frame) == ([], {})
    units, *_ = policy._build_units_and_statuses(frame, {})
    assert old['source_entity'] in units['oid']
    with pytest.raises(TelemetryUnavailable):
        own_hero_state(frame, 0, old['source_entity'], ready=True)


@pytest.mark.parametrize('same_card', [True, False])
def test_duplicate_card_or_slot_is_rejected_even_for_direct_skill_lookup(same_card):
    frame = hero_frame(26000093)
    other = hero_frame(26000093 if same_card else 26000072)
    other.units[0].uid = 5000099
    frame.units.append(other.units[0])
    row = other.meta['hero_runtime']['states'][0]
    row.update(source_entity=5000099, controller_slot=1 if same_card else 0)
    frame.meta['hero_runtime']['states'].append(row)
    with pytest.raises(TelemetryUnavailable, match='multiple skill sources'):
        own_hero_state(frame, 0, 5000006, ready=True)


@pytest.mark.parametrize('cid', [26000093, 203000000])
def test_model_skill_slot_targets_only_last_carrier_and_stops_when_spent(cid, loaded_crrl, monkeypatch):
    import torch

    frame = redeploy(redeploy(hero_frame(cid), 5000100), 5000060)
    policy = CrRlPolicy(loaded_crrl, 0, hero_cards=(cid,))
    def select_first_skill(logits):
        scores = torch.zeros_like(logits)
        scores[:, 5] = 1
        return scores
    monkeypatch.setattr(policy.net, 'policy_logits', select_first_skill)
    action, = policy.step(frame).decoded.actions
    assert action.kind == ActionKind.ACTIVATE_ABILITY and action.source_entity == 5000060
    frame = advance(frame, frame.tick + 5)
    frame.meta['hero_runtime']['states'][0].update(available=False, phase='exhausted', charges=0)
    action, = policy.step(frame).decoded.actions
    assert action.kind == ActionKind.WAIT
    frame.meta['hero_runtime']['non_carriers'].clear()
    with pytest.raises(TelemetryUnavailable):
        policy.step(frame)
