"""Export the installed-game runtime with a fresh, device-neutral configuration."""
import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
RUNTIME_FILES = '''
LICENSE
NOTICE
run.py
Setup.cmd
Check-Device.cmd
Start-Online-AI.cmd
Stop-Online-AI.cmd
Observe-Online-AI.cmd
requirements.txt
constraints.txt
tools/Setup.ps1
tools/Launch.ps1
tools/Install-Game.ps1
native_channel/training.py
native_channel/link.py
native_channel/rotation.py
native_channel/Diagnose.py
game/training.json
profiles/heroes-16.635.1.json
bin/adb/adb.exe
bin/adb/AdbWinApi.dll
bin/adb/AdbWinUsbApi.dll
bin/adb/NOTICE.txt
data/LICENSE
data/competitive-16.635/card_logic.json.gz
data/competitive-16.635/card_specs.json.gz
data/competitive-16.635/effects.json.gz
docs/ClashMaster-LICENSE.txt
app/contracts.py
app/cr_rl_adapter.py
app/enemy_ability_cost.py
app/evolution_runtime.py
app/execution.py
app/hero_execution.py
app/hero_registry.py
app/native_frames.py
app/observe_online.py
app/portable_config.py
app/preflight.py
app/tower_telemetry.py
vendor/RoyaleViser-review/LICENSE
vendor/RoyaleViser-review/royaleviser/__init__.py
vendor/RoyaleViser-review/royaleviser/cards.json
vendor/RoyaleViser-review/royaleviser/model.py
vendor/cr-rl-public/LICENSE
vendor/cr-rl-public/cr_ai/__init__.py
vendor/cr-rl-public/cr_ai/config.py
vendor/cr-rl-public/cr_ai/assets/card_vocab.json
vendor/cr-rl-public/cr_ai/assets/place_masks.npz
vendor/cr-rl-public/cr_ai/assets/unit_vocab.json
vendor/cr-rl-public/cr_ai/env/__init__.py
vendor/cr-rl-public/cr_ai/env/engine_adapter.py
vendor/cr-rl-public/cr_ai/env/features.py
vendor/cr-rl-public/cr_ai/env/masks.py
vendor/cr-rl-public/cr_ai/env/opponent_tracker.py
vendor/cr-rl-public/cr_ai/env/rasterize.py
vendor/cr-rl-public/cr_ai/env/tables.py
vendor/cr-rl-public/cr_ai/model/__init__.py
vendor/cr-rl-public/cr_ai/model/net.py
'''.split()


def json_bytes(data):
    return (json.dumps(data, indent=2, ensure_ascii=False) + '\n').encode('utf-8')


def export(output):
    inventory = json.loads((ROOT/'bundle-manifest.json').read_text(encoding='utf-8'))['files']

    def verified_file(name):
        path = ROOT / name
        if not path.is_relative_to(ROOT) or path.resolve() != path or name not in inventory:
            raise ValueError(f'Not an inventoried local file: {name}')
        with path.open('rb') as source:
            if hashlib.file_digest(source, 'sha256').hexdigest() != inventory[name]:
                raise ValueError(f'Workspace file mismatch: {name}')
        return path

    profile_name = 'profiles/nulls-16.635.1.json'
    config = json.loads(verified_file('config.example.json').read_bytes())
    profile = json.loads(verified_file(profile_name).read_bytes())
    reader = profile['readers']['x86_64']
    model = config['paths']['checkpoint']
    apk = profile['prepared_apk']
    if (not apk.startswith('game/') or not apk.endswith('.apk') or
            not model.startswith('models/') or not model.endswith('.pt') or
            not reader['binary'].startswith('bin/readers/x86_64/') or
            not reader['manifest'].startswith('bin/readers/x86_64/') or
            not reader['runtime_validated'] or profile['observer_readers']['x86_64'] != reader['manifest']):
        raise ValueError('Unexpected release paths or reader validation')
    sources = {name: verified_file(name) for name in (*RUNTIME_FILES, apk, model, reader['binary'])}
    reader_manifest = json.loads(verified_file(reader['manifest']).read_bytes())
    if (inventory[apk] != profile['prepared_apk_sha256'] or inventory[model] != profile['checkpoint_sha256'] or
            inventory[reader['binary']] != reader_manifest['binary_sha256']):
        raise ValueError('Release artifact does not match the profile')
    reader_manifest.pop('runtime_validation_evidence', None)
    extension = profile['hero_extension']
    profile['hero_extension'] = {key: value for key, value in extension.items()
                                 if not key.endswith('validation_evidence')}
    config.pop('build', None)
    config['device']['serial'] = '127.0.0.1:5555'
    generated = {
        'README.md': verified_file('docs/DEPLOYMENT.md').read_bytes(),
        'config.example.json': json_bytes(config),
        profile_name: json_bytes(profile),
        reader['manifest']: json_bytes(reader_manifest),
    }
    checksums = {key: inventory[key] for key in sources}
    checksums.update({key: hashlib.sha256(data).hexdigest() for key, data in generated.items()})
    generated['bundle-manifest.json'] = json_bytes({'schema': 'clashroyal-ai-bundle/1',
                                                   'files': dict(sorted(checksums.items()))})
    with output.open('xb') as file:
        try:
            with ZipFile(file, 'w', compression=ZIP_DEFLATED, compresslevel=1) as archive:
                for name, path in sorted(sources.items()):
                    archive.write(path, name, compress_type=ZIP_STORED if name == apk else ZIP_DEFLATED)
                for name, data in sorted(generated.items()):
                    archive.writestr(name, data)
        except BaseException:
            file.close()
            output.unlink()
            raise
    print(f'Created {output} with {len(sources)+len(generated)} files')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='new .zip file')
    args = parser.parse_args()
    if args.output.suffix.lower() != '.zip':
        parser.error('output must end in .zip')
    export(args.output.resolve())
