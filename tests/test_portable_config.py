from copy import deepcopy
import json
from pathlib import Path

import pytest

from portable_config import BUNDLE_ROOT, RuntimeConfig, load_config, sha256


def config_file(tmp_path, edit):
    raw = json.loads((BUNDLE_ROOT / 'config.example.json').read_text(encoding='utf-8'))
    edit(raw)
    target = tmp_path / 'other-computer.json'
    target.write_text(json.dumps(raw), encoding='utf-8')
    return target


def test_reader_and_device_use_one_connection_configuration(tmp_path, monkeypatch):
    target = config_file(tmp_path, lambda raw: raw['device'].update(
        serial='127.0.0.1:17999', adb_server_port=5042, lock_port=27223))
    cfg = load_config(target)
    import tower_telemetry
    monkeypatch.setattr(tower_telemetry, 'get_config', lambda: cfg)
    reader = tower_telemetry.NativeTowerReader()
    assert reader.base == cfg.adb_base()
    assert reader.base[-4:] == ['-P', '5042', '-s', '127.0.0.1:17999']
    assert cfg.path('checkpoint') == BUNDLE_ROOT / 'models/ppo_step724051358.pt'


@pytest.mark.parametrize('change', [
    {'serial': 'x; echo bad'}, {'adb_server_port': '5039'},
    {'lock_port': 5039}, {'lock_port': 0}, {'lock_port': True},
])
def test_bad_connection_settings_fail_before_contacting_device(tmp_path, change):
    target = config_file(tmp_path, lambda raw: raw['device'].update(change))
    with pytest.raises(ValueError):
        load_config(target)


def test_reader_manifest_and_binary_bound_to_engine(tmp_path):
    binary = tmp_path / 'reader'
    binary.write_bytes(b'fixture')
    manifest = tmp_path / 'manifest.json'
    info = {'binary_sha256': sha256(binary), 'target_libg_sha256': 'engine',
            'abi': 'x86_64-linux-android31'}
    manifest.write_text(json.dumps(info))
    profile = {'engine_sha256': 'engine', 'readers': {'x86_64': {
        'binary': 'reader', 'manifest': 'manifest.json', 'runtime_validated': True}}}
    cfg = RuntimeConfig(tmp_path, {'device': {'expected_abi': 'x86_64'}}, profile)
    assert cfg.reader() == binary
    profile['capabilities'] = {'evolution_state': True}
    with pytest.raises(ValueError, match='evolution telemetry'):
        cfg.reader()
    manifest.write_text(json.dumps(info | {'evolution_schema': 'firstlight-evolution/1'}))
    assert cfg.reader() == binary
    binary.write_bytes(b'wrong binary')
    with pytest.raises(ValueError, match='hash mismatch'):
        cfg.reader()


def test_unvalidated_abi_does_not_silently_use_x86_reader(tmp_path):
    cfg = load_config(config_file(tmp_path, lambda raw: raw['device'].update(expected_abi='arm64-v8a')))
    with pytest.raises(ValueError, match='No validated reader'):
        cfg.reader()


def test_enabled_cards_require_exact_registry():
    cfg = load_config(BUNDLE_ROOT / 'config.example.json')
    assert cfg.profile['capabilities']['evolution_state'] is True
    assert cfg.profile['capabilities']['activate_ability'] is True
    assert cfg.profile['capabilities']['hero_ability_state'] is True
    from hero_registry import VALIDATED_CARDS, configured_hero_cards, registry_digest_for_cards
    extension=cfg.profile['hero_extension']
    assert set(extension['supported_cards'])==VALIDATED_CARDS
    enabled=configured_hero_cards(extension)
    assert set(extension['field_test_cards'])==enabled-VALIDATED_CARDS
    assert registry_digest_for_cards(enabled)==extension['registry_sha256']
    with pytest.raises(ValueError,match='hero capability profile'):
        configured_hero_cards({**extension,'field_test_cards':[26000106]})


def test_missing_device_explains_configuration_and_manual_start(monkeypatch):
    import preflight
    cfg = load_config(BUNDLE_ROOT / 'config.example.json')
    def unavailable(*args):
        raise RuntimeError('device not found')
    monkeypatch.setattr(preflight, 'adb', unavailable)
    with pytest.raises(RuntimeError, match='Open the emulator.*device.serial'):
        preflight.check_reader_device(cfg)


def test_verify_only_does_not_start_observation_or_play(monkeypatch):
    import importlib.util
    import preflight
    import sys
    spec = importlib.util.spec_from_file_location('portable_run', BUNDLE_ROOT / 'run.py')
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    seen = []
    monkeypatch.setattr(preflight, 'verify_bundle', lambda cfg: seen.append('verified'))
    def unexpected(*args, **kwargs):
        pytest.fail('A verification-only command must not start the device/model')
    monkeypatch.setattr(preflight, 'check_files', unexpected)
    monkeypatch.setattr(preflight, 'check_reader_device', unexpected)
    monkeypatch.setattr(sys, 'argv', ['run.py', '--verify-bundle'])
    assert entry.main() == 0
    assert seen == ['verified']
