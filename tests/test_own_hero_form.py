from copy import deepcopy

import pytest
import torch

from contracts import ActionKind, ActionV1, TargetKind, UnsupportedFrame
from cr_rl_adapter import CrRlPolicy
from execution import Executor
from hero_registry import HEROES
from native_frames import redact_frame
from royaleviser.model import Names
from test_cr_rl_adapter import loaded_crrl
from test_generic_heroes import hero_frame


ICE = HEROES[203000023]


@pytest.mark.parametrize('actor',[0,1])
def test_equipped_ice_wizard_uses_base_play_wire_and_hero_tensors(loaded_crrl,monkeypatch,actor):
    frame = hero_frame(ICE.card_id,actor)
    policy = CrRlPolicy(loaded_crrl,actor,hero_cards=[ICE.card_id])
    observation = {}
    hook = loaded_crrl.model.register_forward_pre_hook(lambda _model,args: observation.update(args[0]))
    try:
        logits = torch.tensor([[-10.,10.,-10.,-10.,-10.,-10.,-10.]])
        monkeypatch.setattr(loaded_crrl.model,'policy_logits',lambda _:logits)
        action, = policy.step(frame).decoded.actions
        assert action.card_id==ICE.base_card_id and action.metadata['hero_form_card_id']==ICE.card_id
        assert observation['deck_form'][0,0]==2 and observation['hand_form'][0,0]==2
        assert observation['hand_ext'][0,0].tolist()==[1.,1.]
        assert observation['card_mask'][0,5]
        logits[0,1],logits[0,5]=-10,10
        skill, = policy.step(frame).decoded.actions
        assert skill.card_id==ICE.card_id and skill.ability_id==ICE.ability_id
    finally:
        hook.remove()
    assert redact_frame(frame,1-actor)['meta']['hero_loadout'] is None
    with pytest.raises(UnsupportedFrame,match='negotiation'):
        CrRlPolicy(loaded_crrl,actor,hero_cards=[]).step(frame)


def test_hero_deployment_requires_same_loadout_and_fresh_own_form():
    landed = hero_frame(ICE.card_id)
    before = deepcopy(landed)
    before.units.pop(0)
    before.meta['hero_runtime']['states'].clear()
    action = ActionV1(owner=0, kind=ActionKind.PLAY_CARD, card_id=ICE.base_card_id,
        hand_slot=0, target_kind=TargetKind.GRID, target_grid=(9,8),
        metadata={'hero_form_card_id':ICE.card_id})
    executor = Executor(0,Names.live(),ability_session=123,ability_cards=[ICE.card_id])
    executor.plan([action],before,0)
    unequipped = deepcopy(before)
    unequipped.meta['hero_loadout']['slots'].clear()
    assert executor.ready(unequipped,0,0) is None
    assert executor.dropped['hero_loadout_changed']==1

    executor.plan([action],before,0)
    plan=executor.ready(before,0,0)
    play_id, wire=executor.sent(plan,before,0)
    assert wire=={'slot':0,'x':9500,'y':8500,'tick':200}
    executor.acknowledge({'id':play_id,'ok':True})
    landed.tick=205
    landed.players[0].hand[0]='Goblins'
    landed.meta['hero_loadout']['sample_tick']=205
    ordinary=deepcopy(landed)
    ordinary.units[0].name='IceWizard'
    ordinary.units[0].extra['card_id']=ICE.base_card_id
    executor.observe(ordinary,.25)
    assert executor.busy
    executor.observe(landed,.25)
    assert not executor.busy and executor.stats['hero_form_confirmed']==1
