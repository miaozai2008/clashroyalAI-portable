from copy import deepcopy

import pytest
import torch

from contracts import ActionKind, ActionV1, TargetKind
from cr_rl_adapter import CrRlPolicy
from evolution_runtime import EVOLUTION_SCHEMA, own_evolution_states
from execution import Executor
from native_frames import NativeFrameDecoder, redact_frame
from royaleviser.model import Names
from test_cr_rl_adapter import loaded_crrl
from test_native_frames import packet
from tower_telemetry import TelemetryUnavailable


def _packet(progress, *, actor=0, tick=100, battle='one'):
    row = packet(actor=actor, tick=tick, battle=battle)
    row['full_state']['evolution_runtime'] = dict(
        schema=EVOLUTION_SCHEMA, owner=actor, battle=battle, sample_tick=tick,
        slots=[dict(deck_slot=0, card_id=26000000, form='Knight_EV1',
                    progress=progress, required=2)])
    return row


@pytest.mark.parametrize('actor', [0, 1])
def test_checkpoint_consumes_equipment_and_observed_progress(loaded_crrl, actor, monkeypatch):
    decoder = NativeFrameDecoder()
    policy = CrRlPolicy(loaded_crrl, actor)
    observed = []
    hook = policy.net.register_forward_pre_hook(lambda _model, args: observed.append(args[0]))
    try:
        logits = torch.tensor([[-10., 10., -10., -10., -10., -10., -10.]])
        monkeypatch.setattr(policy.net, 'policy_logits', lambda _: logits)
        for i, progress in enumerate((0, 1, 2, 0)):
            row = _packet(progress, actor=actor, tick=100 + i * 5)
            if i == 2:
                row['full_state']['hand'] = [4, 1, 2, 3]
                row['full_state']['cycle'] = [0, 5, 6, 7]
            elif i == 3:
                row['full_state']['units'].append(dict(
                    uid=5000006, owner=actor, x=4000, y=16000, kind=0,
                    name='Knight_EV1', hp=1000, max_hp=1000, data_id=34000000,
                    data_type=34, card_id=26000000, shield=None))
            frame = decoder.convert(row)
            action, = policy.step(frame).decoded.actions
            tensors = observed[-1]
            index = 4 if i == 2 else 0
            assert tensors['deck_form'][0].tolist() == [1, 0, 0, 0, 0, 0, 0, 0]
            assert tensors['hand_form'][0, index] == 1
            assert tensors['hand_ext'][0, index].tolist() == [int(progress == 2), progress / 2]
            assert tensors['hand_form'][0, 1] == 0  # An Archer without equipment.
            if i != 2:
                assert action.card_id == 26000000
                assert action.metadata['evolution_ready'] is False
        ready = decoder.convert(_packet(2, actor=actor, tick=125))
        action, = policy.step(ready).decoded.actions
        assert action.card_id == 26000000 and action.metadata['evolution_ready'] is True
    finally:
        hook.remove()


def test_evolution_telemetry_is_current_and_visible_only_to_the_actor():
    row = _packet(1, actor=1)
    frame = NativeFrameDecoder().convert(row)
    assert own_evolution_states(frame, 1, Names.live())[26000000].progress == 1
    assert redact_frame(frame, 1)['meta']['evolution_runtime']['owner'] == 1
    assert redact_frame(frame, 0)['meta']['evolution_runtime'] is None
    for override in (dict(owner=0), dict(battle='earlier'), dict(sample_tick=99), dict(slots=[{}])):
        bad = deepcopy(row)
        bad['full_state']['evolution_runtime'].update(override)
        with pytest.raises(TelemetryUnavailable):
            own_evolution_states(NativeFrameDecoder().convert(bad), 1, Names.live())


def test_multiple_equipped_cards_use_their_own_progress_and_thresholds():
    row = _packet(1)
    row['full_state']['deck'][3] = 28000008
    row['full_state']['evolution_runtime']['slots'].append(dict(
        deck_slot=3, card_id=28000008, form='Zap_EV1', progress=2, required=2))
    frame = NativeFrameDecoder().convert(row)
    states = own_evolution_states(frame, 0, Names.live())
    assert set(states) == {26000000, 28000008}
    assert not states[26000000].ready
    assert states[28000008].ready


@pytest.mark.parametrize('before,after,counter', [
    (1, 2, 'evolution_charge_confirmed'), (2, 0, 'evolution_confirmed'),
])
def test_equipped_play_needs_a_current_hand_and_a_matching_progress_transition(before, after, counter):
    decoder = NativeFrameDecoder()
    frame = decoder.convert(_packet(before))
    execute = Executor(0, Names.live())
    action = ActionV1(owner=0, kind=ActionKind.PLAY_CARD, card_id=26000000, hand_slot=0,
                      target_kind=TargetKind.GRID, target_grid=(9, 8),
                      metadata={'evolution_ready': before == 2})
    execute.plan((action,), frame, 0)
    plan = execute.ready(frame, 0, 0)
    play_id, wire = execute.sent(plan, frame, 0)
    assert wire == {'slot': 0, 'x': 9500, 'y': 8500, 'tick': 100}
    execute.acknowledge({'id': play_id, 'ok': True})
    assert execute.busy
    for progress, battle in ((before, 'one'), (after, 'other'), (after, 'one')):
        row = _packet(progress, tick=105, battle=battle)
        row['full_state']['hand'] = [4, 1, 2, 3]
        row['full_state']['cycle'] = [5, 6, 7, 0]
        execute.observe(decoder.convert(row), .25)
        assert execute.busy == (progress != after or battle != 'one')
    assert execute.stats[counter] == 1

    execute.plan((action,), frame, 1)
    changed = decoder.convert(_packet(after, tick=110))
    assert execute.ready(changed, 1, 1) is None
    assert execute.dropped['evolution_state_changed'] == 1
