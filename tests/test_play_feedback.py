import json

import pytest

from tools.audit_play_feedback import audit, rotation


BEFORE = dict(owner=1, deck=list(range(8)), hand=[7, 0, 3, 6], cycle=[5, 2, 1, 4])
AFTER = BEFORE | dict(hand=[7, 5, 3, 6], cycle=[2, 1, 4, 0])


def test_exact_slot_and_cycle_rotation():
    assert rotation(BEFORE, AFTER, 1)
    assert not rotation(BEFORE, AFTER, 2)
    assert not rotation(BEFORE, AFTER | dict(owner=0), 1)
    assert not rotation(BEFORE, AFTER | dict(cycle=[2, 1, 0, 4]), 1)


@pytest.mark.parametrize('generation, delay, expected', [
    (1, 1.4, 'rotation'), (2, 1.4, 'no_change'), (1, 3.1, 'no_change')])
def test_audit_keeps_ack_and_observation_separate(tmp_path, generation, delay, expected):
    events = [dict(kind='match_start', host_monotonic=1),
              dict(kind='sent', action_kind='play_card', host_monotonic=2, id=9,
                   frame_tick=20, reference_tick=21, request=dict(slot=1)),
              dict(kind='play_result', id=9, ok=True, host_monotonic=2.3)]
    samples = [dict(full_state=BEFORE, host_monotonic=1.9, generation=1, tick=20),
               dict(full_state=AFTER, host_monotonic=2+delay, generation=generation, tick=50)]
    for name, rows in [('events', events), ('towers', samples)]:
        (tmp_path / (name + '.jsonl')).write_text(''.join(json.dumps(r) + '\n' for r in rows))
    assert audit(tmp_path)['plays'] == {'accepted_' + expected: 1}
