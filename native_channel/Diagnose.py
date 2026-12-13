"""User-run diagnostics. Read only this build's log tag, module presence and local listener."""
from pathlib import Path
import os
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from portable_config import get_config
from preflight import adb, check_reader_device

def main():
    cfg = get_config()
    folder = cfg.path('logs')
    temp = folder/'.adb-temp'
    temp.mkdir(exist_ok=True,parents=True)
    os.environ['TMP'] = os.environ['TEMP'] = str(temp)
    pid = check_reader_device(cfg,connect=True)
    output = folder/'independent-startup.log'
    with output.open('a',encoding='utf-8') as log:
        def report(line):
            print(line,flush=True)
            print(line,file=log,flush=True)
        report(f'Training process {pid}')
        report(adb(cfg,'shell',f'logcat -d --pid={pid} -s LocalPlay:I') or 'No LocalPlay messages')
        for lib in ('libg.so','libroyalebot.so'):
            maps = adb(cfg,'shell',f"""su -c 'grep "/{lib}$" /proc/{pid}/maps || true'""")
            parts = [line.split() for line in maps.splitlines() if len(line.split())>=6]
            report(f'{lib} segments {len(parts)}, file offset zero {any(int(p[2],16)==0 for p in parts)}, arm64 {any("/lib/arm64/" in p[-1] for p in parts)}')
        listener = adb(cfg,'shell',"""su -c 'grep -c "@nulls.training.cract1$" /proc/net/unix || true'""")
        report('Training socket count '+listener)

if __name__=='__main__':
    main()
