from copy import deepcopy
from pathlib import Path

import pytest
from contracts import ActionKind, ActionV1, UnsupportedFrame
from cr_rl_adapter import CrRlPolicy
from execution import Executor
from hero_execution import own_hero_state, validate_hero_frame
from hero_registry import HEROES
from royaleviser.model import Names
from test_cr_rl_adapter import loaded_crrl
from test_hero_execution import prince_frame, spent
from tower_telemetry import TelemetryUnavailable


def hero_frame(cid, actor=0):
    frame = prince_frame(actor)
    spec = HEROES[cid]
    player = frame.players[actor]
    player.deck = [spec.name if n == 'LittlePrince' else n for n in player.deck]
    player.hand = [spec.name if n == 'LittlePrince' else n for n in player.hand]
    unit = frame.units[0]
    unit.name = spec.source
    unit.extra.update(card_id=cid, data_id=spec.source_gid)
    frame.meta['hero_runtime']['states'][0].update(source_card_id=cid, ability_id=spec.ability_id, elixir_cost=1)
    if spec.base_card_id:
        frame.meta['hero_loadout'] = dict(schema='firstlight-hero-loadout/1', owner=actor,
            battle=frame.meta['native_battle'], sample_tick=frame.tick, slots=[
                dict(deck_slot=0, base_card_id=spec.base_card_id, card_id=cid, spell=spec.form_spell)])
    return frame


@pytest.mark.parametrize('cid', sorted(HEROES))
@pytest.mark.parametrize('actor', [0, 1])
def test_registry_hero_joins_real_model_and_confirms_only_same_source(cid, actor, loaded_crrl):
    spec = HEROES[cid]
    frame = hero_frame(cid, actor)
    runner = CrRlPolicy(loaded_crrl, actor, sample=False, hero_cards=(cid,))
    ab_rows, ab_map = runner._collect_own_abilities(frame)
    assert len(ab_rows) == 1 and ab_rows[0]['ability_id'] == spec.ability_id
    assert ab_rows[0]['available'] is True and ab_rows[0]['cost'] == 1
    assert ab_map == {5000006: (True, 1)}
    dec = runner.step(frame)
    assert dec is not None and len(dec.decoded.actions) == 1
    executor = Executor(actor, Names.live(), ability_session=123, ability_cards=(cid,))
    executor.plan([ActionV1(owner=actor,kind=ActionKind.ACTIVATE_ABILITY,
                  source_entity=5000006,ability_id=spec.ability_id)],frame,0)
    plan = executor.ready(frame,0,0)
    ident, request = executor.sent(plan,frame,0)
    assert request['source_card_id'] == cid and plan.card_name == spec.name
    executor.acknowledge({'name':'ability_result','id':ident,'session':123,'ok':True,**request})
    invalid = spent(frame)
    invalid.meta['hero_runtime']['states'][0]['controller_slot'] = 1
    executor.observe(invalid,.25)
    assert executor.busy and not executor.stats['ability_confirmed']
    executor.observe(spent(frame),.5)
    assert executor.stats['ability_confirmed'] == 1


@pytest.mark.parametrize('cid', sorted(HEROES))
def test_other_hero_identity_cannot_borrow_a_controller_or_ability(cid):
    frame = hero_frame(cid)
    other = next(s for s in HEROES.values() if s.card_id != cid)
    frame.meta['hero_runtime']['states'][0].update(source_card_id=other.card_id,ability_id=other.ability_id)
    with pytest.raises(TelemetryUnavailable): own_hero_state(frame,0,5000006,ready=True)
    with pytest.raises(TelemetryUnavailable): validate_hero_frame(frame,0)


def test_unnegotiated_card_is_not_enabled_by_a_session_alone(loaded_crrl):
    cid = 26000072
    frame = hero_frame(cid)
    with pytest.raises(UnsupportedFrame): CrRlPolicy(loaded_crrl, 0, hero_cards=(26000093,)).step(frame)
    with pytest.raises(UnsupportedFrame,match='validated'):
        Executor(0,Names.live(),ability_session=123,ability_cards=(26000093,)).plan([
            ActionV1(owner=0,kind=ActionKind.ACTIVATE_ABILITY,source_entity=5000006,
                     ability_id=HEROES[cid].ability_id)],frame,0)


def test_generated_native_registry_matches_python_identities():
    import importlib.util
    path=Path(__file__).resolve().parents[1]/'tools/generate_hero_registry.py'
    spec=importlib.util.spec_from_file_location('generate_registry',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    assert (path.parents[1]/'reader/hero_registry.h').read_text(encoding='utf-8') == module.render()


def test_spent_charge_can_be_active_but_status_alone_never_confirms():
    frame=hero_frame(26000074)
    spec=HEROES[26000074]
    executor=Executor(0,Names.live(),ability_session=123,ability_cards=(spec.card_id,))
    executor.plan([ActionV1(owner=0,kind=ActionKind.ACTIVATE_ABILITY,
        source_entity=5000006,ability_id=spec.ability_id)],frame,0)
    plan=executor.ready(frame,0,0);ident,request=executor.sent(plan,frame,0)
    executor.acknowledge({'name':'ability_result','id':ident,'session':123,'ok':True,**request})
    active=spent(frame)
    active.meta['hero_runtime']['states'][0].update(phase='active',charges=1)
    executor.observe(active,.5)
    assert executor.busy and not executor.stats['ability_confirmed']
    active.meta['hero_runtime']['states'][0]['charges']=0
    executor.observe(active,.6)
    assert executor.stats['ability_confirmed']==1
