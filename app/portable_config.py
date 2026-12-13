"""Literal configuration shared by the runner, reader and deployment tools."""
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import sys

BUNDLE_ROOT = Path(__file__).resolve().parents[1]


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def bootstrap():
    packages = ('RoyaleViser-review', 'cr-rl-public')
    for name in packages:
        path = str(BUNDLE_ROOT / 'vendor' / name)
        if path not in sys.path:
            sys.path.insert(0, path)
    # Do not inherit a previous deployment's static-data paths or local .pth.
    os.environ['CR_RL_DATA_ROOT'] = str(BUNDLE_ROOT / 'data/competitive-16.635')
    os.environ['ROYALEVISER_CARDS'] = str(BUNDLE_ROOT / 'vendor/RoyaleViser-review/royaleviser/cards.json')


@dataclass(frozen=True)
class RuntimeConfig:
    root: Path
    raw: dict
    profile: dict

    def path(self, key):
        value = self.raw['paths'][key]
        path = Path(os.path.expandvars(value)).expanduser()
        return (self.root / path).resolve() if not path.is_absolute() else path.resolve()

    @property
    def serial(self):
        return self.raw['device']['serial']

    def adb_base(self):
        return [str(self.path('adb')), '-P', str(self.raw['device']['adb_server_port']), '-s', self.serial]

    def reader(self):
        abi = self.raw['device']['expected_abi']
        if abi not in self.profile['readers']:
            raise ValueError(f'No validated reader for device ABI {abi}; this bundle targets MuMu Android 12 x86_64')
        spec = self.profile['readers'][abi]
        if not spec.get('runtime_validated'):
            raise ValueError('Reader ABI has not passed runtime validation')
        binary, manifest = self.root / spec['binary'], self.root / spec['manifest']
        info = json.loads(manifest.read_text(encoding='utf-8-sig'))
        expected_prefix = {'x86_64': 'x86_64-linux-android', 'arm64-v8a': 'aarch64-linux-android'}.get(abi)
        if (not expected_prefix or not info.get('abi', '').startswith(expected_prefix)
                or info['target_libg_sha256'] != self.profile['engine_sha256']
                or sha256(binary) != info['binary_sha256']):
            raise ValueError('Reader binary/profile hash mismatch')
        if self.profile.get('capabilities', {}).get('evolution_state'):
            from evolution_runtime import EVOLUTION_SCHEMA
            if info.get('evolution_schema') != EVOLUTION_SCHEMA:
                raise ValueError('Reader does not provide the configured evolution telemetry')
        extension = self.profile.get('hero_extension', {})
        if extension:
            from hero_execution import LOADOUT_SCHEMA
            from hero_registry import HEROES, configured_hero_cards
            if (any(HEROES[cid].base_card_id for cid in configured_hero_cards(extension))
                    and info.get('hero_loadout_schema') != LOADOUT_SCHEMA):
                raise ValueError('Reader does not provide the configured hero loadout telemetry')
        return binary


def load_config(path=None):
    env_cfg = os.environ.get('CLASHROYAL_AI_CONFIG') or os.environ.get('FIRSTLIGHT_CONFIG')
    source = Path(path or env_cfg or (BUNDLE_ROOT / 'config.json')).resolve()
    raw = json.loads(source.read_text(encoding='utf-8-sig'))
    if raw.get('schema') not in ('clashroyal-ai-portable/1', 'firstlight-portable/1'):
        raise ValueError('Unsupported config schema')
    device = raw['device']
    if not isinstance(device['serial'], str) or not re.fullmatch(r'[A-Za-z0-9_.:\[\]-]+', device['serial']):
        raise ValueError('Invalid ADB serial')
    for name in ('adb_server_port', 'lock_port'):
        if type(device[name]) is not int or not 1 <= device[name] <= 65535:
            raise ValueError('Invalid port: ' + name)
    if device['adb_server_port'] == device['lock_port']:
        raise ValueError('ADB and lock ports must be distinct')
    for key in ('adb', 'python', 'checkpoint', 'logs'):
        if not isinstance(raw['paths'][key], str) or not raw['paths'][key].strip():
            raise ValueError('Missing path setting: ' + key)
    profile = json.loads((BUNDLE_ROOT / 'profiles/nulls-16.635.1.json').read_text(encoding='utf-8'))
    if profile['package'] != 'nullsroyale.rel.free':
        raise ValueError('This adapter supports Nulls Royale only')
    return RuntimeConfig(BUNDLE_ROOT, raw, profile)


@lru_cache(maxsize=1)
def get_config():
    return load_config()
