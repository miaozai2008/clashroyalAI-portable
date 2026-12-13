"""Align external, read-only tower snapshots with the native observation clock."""
from collections import deque
import json
from pathlib import Path
from queue import Queue
import subprocess
import threading
import time
from portable_config import get_config,sha256

DEVICE='/data/local/tmp/cr-state-reader'
SCHEMA='firstlight-towers/1'
TERMINAL_SCHEMA='firstlight-terminal/1'


def player_mode(mode):
    """Pinned live-player mode. A matching account alone also occurs in own replays."""
    return type(mode) is int and mode==4


class TelemetryUnavailable(ValueError):
    pass


def requirements(frame):
    """Only the public, living special towers need a runtime record."""
    result={}
    for u in frame.units:
        if u.hp<=0: continue
        if u.name=='DaggerDuchess': result[int(u.uid)]=(int(u.team),'dagger')
        elif u.name=='ChefTowerKing' and any(t.team==u.team and t.name=='ChefTower' and t.hp>0 for t in frame.units):
            result[int(u.uid)]=(int(u.team),'chef')
    return result


def select_snapshot(history,frame,captured_at,now):
    """Use an observed state at this tick, or at most two logic ticks earlier."""
    needed=requirements(frame)
    if not needed:
        return {'schema':SCHEMA,'frame_tick':frame.tick,'sample_tick':frame.tick,'age_ticks':0,'states':[]}
    if not history: raise TelemetryUnavailable('Waiting for special tower troop data')
    if not history[-1][1].get('active'): raise TelemetryUnavailable('No active special tower troop data')
    current_battle=next((r.get('battle') for _,r in reversed(history) if r.get('active')),None)
    frame_battle=frame.meta.get('native_battle')
    if frame_battle is not None and frame_battle!=current_battle:
        raise TelemetryUnavailable('Tower troop data belongs to a different battle')
    for received,row in reversed(history):
        tick=row.get('tick',-100)
        if not row.get('active') or row.get('battle')!=current_battle: continue
        if not isinstance(tick,int) or not 0<=frame.tick-tick<=2: continue
        if not 0<=now-received<=1.5 or abs(received-captured_at)>1.0: continue
        states=row.get('states',[])
        if not isinstance(states,list): continue
        by_uid={s.get('uid'):s for s in states if isinstance(s,dict)}
        if len(by_uid)!=len(states): continue
        if any(uid not in by_uid or by_uid[uid].get('owner')!=owner or by_uid[uid].get('kind')!=kind
               for uid,(owner,kind) in needed.items()): continue
        selected=[dict(by_uid[uid]) for uid in needed]
        return {'schema':SCHEMA,'frame_tick':frame.tick,'sample_tick':tick,
                'age_ticks':frame.tick-tick,'states':selected}
    raise TelemetryUnavailable('Waiting for tower troop data to match the current frame')


def select_clock(history,frame,captured_at,now):
    """A fresh observed native tick; never extrapolate a future game tick."""
    if not history or not 0<=now-captured_at<=.7: return None
    received,row=history[-1]
    tick=row.get('tick')
    if (not row.get('active') or not isinstance(tick,int) or
        ('mode' in row and not player_mode(row['mode'])) or
        not 0<=now-received<=.15 or not frame.tick<=tick<=frame.tick+14): return None
    return {'tick':tick,'sample_age_ms':1000*(now-received),'battle':row.get('battle'),
            'own_elixir':row.get('own_elixir')}


class NativeTowerReader:
    def __init__(self,log_path=None,*,full_state=False,experimental_manifest=None,standalone=False):
        self.settings=get_config()
        self.base=self.settings.adb_base()
        self.log_path=Path(log_path) if log_path else None
        self.lock=threading.Lock(); self.history=deque(maxlen=128)
        self.ready=threading.Event(); self.error=None; self.stopping=False
        self.process=None; self.thread=None; self.reader_pid=None; self.game_pid=None
        self.full_state=full_state
        self.experimental_manifest=Path(experimental_manifest) if experimental_manifest else None
        self.observations=Queue(maxsize=64) if standalone else None
        self.full_latest=None;self.full_count=0;self.full_active=False;self.full_error=None
        self.viewing=False

    def start(self):
        if self.experimental_manifest is not None:
            report=json.loads(self.experimental_manifest.read_text(encoding='utf-8-sig'))
            candidate=self.experimental_manifest.with_name('cr-state-reader')
            if not candidate.is_file():
                candidate=self.experimental_manifest.with_name('firstlight-tower-reader')
            expected={'x86_64':'x86_64-linux-android31','arm64-v8a':'aarch64-linux-android31'}.get(
                self.settings.raw['device']['expected_abi'])
            if (report.get('schema')!='firstlight-tower-reader-build/1' or report.get('abi')!=expected or
                report.get('target_libg_sha256')!=self.settings.profile['engine_sha256'] or
                report.get('binary_sha256')!=sha256(candidate)):
                raise TelemetryUnavailable('Experimental reader identity or hash mismatch')
            binary=candidate
        elif self.observations is not None:
            raise TelemetryUnavailable('Independent observation requires a reader with terminal frame support')
        else:
            binary=self.settings.reader()
        subprocess.run(self.base+['push',str(binary),DEVICE],check=True,capture_output=True,timeout=15)
        subprocess.run(self.base+['shell','chmod','755',DEVICE],check=True,capture_output=True,timeout=10)
        uploaded=subprocess.run(self.base+['shell','sha256sum '+DEVICE],check=True,capture_output=True,text=True,timeout=10)
        hashes=uploaded.stdout.split()
        if not hashes or hashes[0]!=sha256(binary): raise TelemetryUnavailable('Reader hash mismatch after upload')
        out=subprocess.run(self.base+['shell','pidof',self.settings.profile['package']],check=True,capture_output=True,text=True,timeout=10)
        parts=out.stdout.split()
        if len(parts)!=1 or not parts[0].isdigit(): raise TelemetryUnavailable('Expected exactly one game process')
        self.game_pid=int(parts[0])
        option=' --full-state' if self.full_state else ''
        self.process=subprocess.Popen(self.base+['shell',f"su -c '{DEVICE} {self.game_pid}{option}'"],
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8')
        self.thread=threading.Thread(target=self._read,name='tower-runtime-reader',daemon=True)
        self.thread.start()
        if not self.ready.wait(8):
            self.close(); raise TelemetryUnavailable('Tower reader startup timed out')
        if self.error:
            error=self.error; self.close(); raise TelemetryUnavailable(error)
        return self

    def _read(self):
        log=None; battle=None; last_tick=-1
        from native_frames import NativeFrameDecoder,NativeFrameUnavailable
        decoder=NativeFrameDecoder() if self.full_state and self.observations is None else None
        try:
            if self.log_path: log=self.log_path.open('w',encoding='utf-8',buffering=1)
            for line in self.process.stdout:
                row=json.loads(line); received=time.monotonic()
                if log: log.write(json.dumps({'host_monotonic':received,**row})+'\n')
                if row.get('kind')=='tower_reader_ready':
                    if row.get('schema')!=SCHEMA or row.get('pid')!=self.game_pid or not isinstance(row.get('reader_pid'),int):
                        raise TelemetryUnavailable('Tower reader protocol or process mismatch')
                    self.reader_pid=row['reader_pid']
                    if self.observations is not None and row.get('terminal_schema')!=TERMINAL_SCHEMA:
                        raise TelemetryUnavailable('Reader does not support independent terminal frames')
                    self.ready.set()
                elif row.get('kind')=='view_mode':
                    with self.lock:
                        self.viewing=True
                        self.history.clear()
                        self.full_active=False
                        self.full_latest=self.full_error=None
                        battle=None; last_tick=-1
                        if decoder: decoder.reset()
                    if self.observations is not None:
                        self.observations.put_nowait((received,row))
                elif self.observations is not None:
                    with self.lock:
                        if not row.get('active') or row.get('generation') != (
                                self.history[-1][1].get('generation') if self.history else None):
                            self.history.clear()
                        if row.get('active'):
                            if player_mode(row.get('mode')):
                                self.viewing=False
                            self.history.append((received,row))
                    if (row.get('kind')=='battle_terminal' or
                        (row.get('kind')=='tower_runtime' and (
                            row.get('full_state') or row.get('full_state_error') or not row.get('active')))):
                        self.observations.put_nowait((received,row))
                elif row.get('kind') in ('tower_runtime','battle_terminal'):
                    with self.lock:
                        if not row.get('active'):
                            self.history.clear(); battle=None; last_tick=-1
                            self.full_active=False
                            self.full_latest=None
                            if decoder:decoder.reset()
                            continue
                        if row.get('battle')!=battle or row['tick']<last_tick:
                            self.history.clear();self.full_latest=None
                        self.history.append((received,row)); battle=row.get('battle'); last_tick=row['tick']
                        self.full_active=True
                        if player_mode(row.get('mode')):
                            self.viewing=False
                        if row.get('full_state_error'):self.full_error=row['full_state_error']
                        if decoder and row.get('full_state'):
                            try:
                                frame=decoder.convert(row)
                                self.full_count+=1;self.full_latest=(self.full_count,frame,received);self.full_error=None
                            except NativeFrameUnavailable as error:
                                self.full_error=str(error)
            if not self.stopping:
                raise TelemetryUnavailable('Tower reader disconnected. '+self.process.stderr.read().strip())
        except Exception as error:
            self.error=str(error)
        finally:
            self.ready.set()
            if log: log.close()

    def for_frame(self,frame,captured_at):
        if not requirements(frame): return select_snapshot([],frame,captured_at,time.monotonic())
        if self.error: raise TelemetryUnavailable(self.error)
        deadline=time.monotonic()+.1
        while True:
            with self.lock: history=list(self.history)
            try: return select_snapshot(history,frame,captured_at,time.monotonic())
            except TelemetryUnavailable:
                if time.monotonic()>=deadline: raise
                time.sleep(.01)

    def clock_for_frame(self,frame,captured_at):
        if self.error: return None
        with self.lock: history=list(self.history)
        return select_clock(history,frame,captured_at,time.monotonic())

    def full_snapshot(self):
        with self.lock:return self.full_latest

    def close(self):
        self.stopping=True
        if self.reader_pid and self.reader_pid>1:
            # Confirm the exact child executable before sending its termination signal.
            try:
                cmdline=subprocess.run(self.base+['shell',f"su -c 'cat /proc/{self.reader_pid}/cmdline'"],
                    capture_output=True,timeout=3).stdout.split(b'\0')
                if cmdline and cmdline[0].decode('utf-8',errors='replace')==DEVICE:
                    subprocess.run(self.base+['shell',f"su -c 'kill -TERM {self.reader_pid}'"],capture_output=True,timeout=3)
            except (OSError,subprocess.TimeoutExpired): pass
        if self.process:
            try: self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.terminate(); self.process.wait(timeout=3)
        if self.thread: self.thread.join(timeout=2)
