"""Fail before play on missing dependencies, wrong device or unsupported build."""
import importlib
import json
import re
from pathlib import Path
import struct
import subprocess
import sys

from portable_config import sha256


def verify_bundle(cfg):
    manifest = json.loads((cfg.root / 'bundle-manifest.json').read_text(encoding='utf-8'))
    for name, expected in manifest['files'].items():
        path = (cfg.root / name).resolve()
        if not path.is_relative_to(cfg.root.resolve()) or sha256(path) != expected:
            raise ValueError('Bundle file mismatch: ' + name)
    print(f'Bundle hashes OK ({len(manifest["files"])} files)')


def check_files(cfg, *, load_model=False, observe=False):
    if sys.version_info[:2] != (3, 12) or struct.calcsize('P') != 8:
        raise RuntimeError('Use 64-bit Python 3.12 and recreate .venv with Setup.cmd')
    for name in ('torch', 'numpy', 'msgspec'):
        importlib.import_module(name)
    for name in ('royaleviser', 'cr_ai'):
        module = importlib.import_module(name)
        if not Path(module.__file__).resolve().is_relative_to(cfg.root / 'vendor'):
            raise RuntimeError('Unexpected external package path: ' + name)
    if not cfg.path('adb').is_file():
        raise ValueError('ADB executable missing: ' + str(cfg.path('adb')))
    cfg.reader()
    if not observe:
        from hero_registry import REGISTRY_SHA256, configured_hero_cards
        extension = cfg.profile['hero_extension']
        caps = cfg.profile['capabilities']
        if (caps.get('activate_ability') is not True or caps.get('hero_ability_state') is not True
                or extension.get('registry_sha256') != REGISTRY_SHA256 or not configured_hero_cards(extension)):
            raise ValueError('Incomplete or unsupported hero capability profile')
    if sha256(cfg.path('checkpoint')) != cfg.profile['checkpoint_sha256']:
        raise ValueError('Checkpoint SHA-256 mismatch')
    if load_model:
        import torch
        from cr_rl_adapter import load_policy_checkpoint
        torch.set_num_threads(1)
        loaded = load_policy_checkpoint(cfg.path('checkpoint'), device='cpu')
        print('Model OK: ' + loaded.checkpoint_id)
    if observe:
        print('Read-only model dependencies OK.')
    else:
        print('Files/dependencies OK. Capabilities: ' + json.dumps(cfg.profile['capabilities']))


def adb(cfg, *args):
    result = subprocess.run(cfg.adb_base() + list(args), capture_output=True, text=True,
                            encoding='utf-8', errors='replace', timeout=15)
    if result.returncode:
        raise RuntimeError('ADB failed: ' + result.stderr.strip() + ' ' + result.stdout.strip())
    return result.stdout.strip()


def installed_apk_hash(cfg):
    installed = adb(cfg, 'shell', 'pm', 'path', cfg.profile['package'])
    if not re.fullmatch(r'package:/data/app/[A-Za-z0-9_~+=./-]+/base\.apk', installed):
        raise RuntimeError('Expected one game package. Check the device and game version in config.json.')
    hashes = adb(cfg, 'shell', 'sha256sum', installed[8:]).split()
    if not hashes or not re.fullmatch('[0-9a-f]{64}', hashes[0]):
        raise RuntimeError('Stopped because the installed APK SHA-256 could not be read.')
    return hashes[0]


def check_reader_device(cfg, *, connect=False):
    if connect and ':' in cfg.serial:
        adb(cfg, 'connect', cfg.serial)
    try:
        state = adb(cfg, 'get-state')
    except RuntimeError as error:
        raise RuntimeError('Device not connected. Open the emulator and check config.json device.serial. ' + str(error)) from error
    if state != 'device':
        raise RuntimeError('Device is not ready; open the emulator and enable ADB')
    abi = adb(cfg, 'shell', 'getprop ro.product.cpu.abi')
    if abi != cfg.raw['device']['expected_abi']:
        raise RuntimeError('Android guest ABI mismatch: ' + abi)
    api = adb(cfg, 'shell', 'getprop ro.build.version.sdk')
    if not api.isdigit() or int(api) < cfg.profile['minimum_android_api']:
        raise RuntimeError('Android 12/API31 or later is required')
    if adb(cfg, 'shell', "su -c 'id -u'") != '0':
        raise RuntimeError('Enable root for the external read-only collector')
    pid = adb(cfg, 'shell', 'pidof ' + cfg.profile['package']).split()
    if len(pid) != 1 or not pid[0].isdigit():
        raise RuntimeError('Open Nulls Royale and stay in the lobby')
    if adb(cfg, 'shell', "su -c 'test -r /proc/" + pid[0] + "/mem && echo readable'") != 'readable':
        raise RuntimeError('Root cannot read the target process memory')
    return int(pid[0])


