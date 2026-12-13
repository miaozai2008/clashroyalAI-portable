"""Portable entrypoint. Game navigation remains manual."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / 'app'), str(ROOT)]
from portable_config import bootstrap, load_config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / 'config.json')
    parser.add_argument('--stop', action='store_true')
    parser.add_argument('--check', action='store_true', help='offline files/dependency/model check')
    parser.add_argument('--check-device', action='store_true', help='also check ADB/root/game link; never plays')
    parser.add_argument('--observe', action='store_true', help='standalone read-only observer')
    parser.add_argument('--verify-bundle', action='store_true', help='verify immutable bundle payload hashes')
    args, remaining = parser.parse_known_args()
    os.environ['CLASHROYAL_AI_CONFIG'] = str(args.config.resolve())
    cfg = load_config(args.config)
    # Isolate adb.exe daemon's adb.log from %TEMP%\adb.log (often locked or owned
    # by an elevated MuMu/system adb process on Windows).
    adb_temp = cfg.path('logs') / '.adb-temp'
    adb_temp.mkdir(parents=True, exist_ok=True)
    os.environ['TMP'] = str(adb_temp)
    os.environ['TEMP'] = str(adb_temp)
    if args.stop:
        cfg.path('logs').mkdir(parents=True, exist_ok=True)
        (cfg.path('logs') / 'stop.request').write_text('stop', encoding='utf-8')
        print('Stop requested; pending plays will be cancelled.')
        return 0
    from preflight import check_files, check_reader_device, verify_bundle
    if args.verify_bundle:
        verify_bundle(cfg)
        if not args.check and not args.check_device and not args.observe and not remaining:
            return 0
    bootstrap()
    if args.observe:
        check_files(cfg, load_model=args.check or args.check_device, observe=True)
        if args.check_device:
            check_reader_device(cfg, connect=True)
        if args.check or args.check_device:
            return 0
        from observe_online import main as observe
        return observe(cfg, remaining)
    from native_channel import training
    if args.check or args.check_device:
        training.main(['--check-device' if args.check_device else '--check'])
    elif '--play' in remaining:
        training.main([arg for arg in remaining if arg != '--native-input'])
    else:
        parser.error('Choose --check, --check-device, --observe or --play')
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, OSError, RuntimeError, ImportError, KeyError, subprocess.SubprocessError) as error:
        print(f'Start failed: {error}', file=sys.stderr)
        raise SystemExit(1)
