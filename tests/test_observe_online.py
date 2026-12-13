import importlib.util
import sys
import time

from observe_online import Observer
from portable_config import BUNDLE_ROOT
from test_cr_rl_adapter import loaded_crrl
from test_native_frames import packet
from tower_telemetry import TERMINAL_SCHEMA


def terminal(generation, tick, raw):
    return dict(kind='battle_terminal', schema=TERMINAL_SCHEMA, generation=generation,
                tick=tick, world_result_raw=raw, winner=raw if raw in (0, 1) else None)


def test_independent_observation_runs_model_and_orders_results(loaded_crrl):
    events, frames = [], []
    observer = Observer(loaded_crrl, lambda kind, **body: events.append((kind,body)), frames.append)
    first = packet(actor=1, tick=200, battle='reused') | {'generation':1}
    observer.receive(first, time.monotonic())
    observer.receive(terminal(1, 199, 0), time.monotonic())
    assert observer.match['decisions'] == 1
    assert frames[0]['players'][0]['hand'] == []
    assert any(kind=='decision' and body['actions'] for kind,body in events)

    observer.receive(terminal(1, 203, 1), time.monotonic())
    observer.receive(first, time.monotonic())  # old frame cannot reopen the match
    assert observer.match is None
    assert observer.matches[0]['terminal'] == {'tick':203,'winner':1,'world_result_raw':1}

    second = packet(actor=0, tick=10, battle='reused') | {'generation':2}
    observer.receive(second, time.monotonic())
    observer.receive(terminal(1, 203, 1), time.monotonic())  # late previous result
    observer.receive(terminal(2, 11, 2), time.monotonic())
    assert [result['actor'] for result in observer.matches] == [1,0]
    assert observer.matches[1]['terminal']['winner'] is None
    assert len([kind for kind,body in events if kind=='match_end']) == 2


def test_leaving_or_changing_battle_without_result_keeps_winner_unknown():
    observer = Observer(None, lambda *args, **kwargs: None, lambda frame: None)
    row = dict(active=True, tick=5, generation=1, full_state_error='snapshot_changed')
    observer.receive(row, time.monotonic())
    observer.receive(dict(active=False, generation=1), time.monotonic())
    observer.receive(row | {'generation':2}, time.monotonic())
    observer.receive(row | {'generation':3}, time.monotonic())
    assert [r['end_reason'] for r in observer.matches] == ['left_battle','battle_changed']
    assert all(r['terminal'] is None for r in observer.matches)


def test_observe_entry_bypasses_play_preflight(monkeypatch):
    import observe_online
    import preflight

    spec = importlib.util.spec_from_file_location('portable_observe_run', BUNDLE_ROOT/'run.py')
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    seen = []
    monkeypatch.setattr(preflight, 'check_files',
                        lambda cfg, **kwargs: seen.append(kwargs))
    monkeypatch.setattr(preflight, 'check_reader_device',
                        lambda cfg: (_ for _ in ()).throw(AssertionError('play preflight')))
    monkeypatch.setattr(observe_online, 'main',
                        lambda cfg, argv: seen.append(argv) or 0)
    monkeypatch.setattr(sys, 'argv', ['run.py','--observe','--once'])
    assert entry.main() == 0
    assert seen == [{'load_model':False,'observe':True},['--once']]
