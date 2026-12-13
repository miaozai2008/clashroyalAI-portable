import importlib.util
import json
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location('inspect_run', Path(__file__).parents[1] / 'tools/inspect_run.py')
tool = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tool)


def decision(tick, kind='wait', elixir=10000):
    return {'kind': 'decision', 'tick': tick, 'own_elixir_milli': elixir,
            'actions': [{'kind': kind}], 'inference_ms': 100}


def test_wait_is_separate_from_execution_and_resets_at_match_boundary():
    rows = [{'kind': 'hello', 'account': 'must not appear'}, {'kind': 'match_start', 'number': 1},
            decision(10), decision(15), decision(20), decision(25, 'play_card'),
            {'kind': 'sent'}, {'kind': 'play_result', 'ok': True, 'send_to_native_ack_ms': 250},
            {'kind': 'match_end', 'end_reason': 'game_over', 'execution': {'halted': False}},
            {'kind': 'match_start', 'number': 2}, decision(10)]
    result = tool.summarize(rows)
    first, second = result['matches']
    assert first['capped_wait_decisions'] == 3 and first['longest_capped_wait_span_ms'] == 500
    assert first['sent'] == first['native_accepted'] == 1 and first['native_rejected'] == 0
    assert first['submit_to_native_ack']['p50_ms'] == 250
    assert second['longest_capped_wait_span_ms'] == 0 and second['end_reason'] is None
    assert 'must not appear' not in json.dumps(result)


def test_clock_gap_does_not_count_as_continuous_wait():
    result = tool.summarize([{'kind': 'match_start'}, decision(10), decision(100), decision(105)])
    assert result['matches'][0]['longest_capped_wait_span_ms'] == 250


def test_ability_ack_and_confirmation_are_separate_from_card_statistics():
    rows=[{'kind':'match_start'},{'kind':'ability_sent'},
          {'kind':'ability_result','ok':True},{'kind':'ability_confirmed'}]
    match=tool.summarize(rows)['matches'][0]
    assert match['sent']==match['native_accepted']==0
    assert match['ability_sent']==match['ability_native_accepted']==match['ability_confirmed']==1


def test_incomplete_tail_is_reported_but_complete_corruption_fails(tmp_path):
    path = tmp_path / 'events.jsonl'
    path.write_text('{"kind":"match_start"}\n{"kind":', encoding='utf-8')
    result = tool.inspect_run(tmp_path)
    assert result['event_counts'] == {'match_start': 1} and result['warnings']
    path.write_text('{"kind":"match_start"}\n{"kind":\n', encoding='utf-8')
    with pytest.raises(ValueError, match='malformed complete'):
        tool.inspect_run(path)
