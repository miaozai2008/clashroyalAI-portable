"""Play manually started matches without navigating the game."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
from queue import Empty
import socket
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'app'), str(ROOT)]
from portable_config import bootstrap, get_config
bootstrap()

from contracts import ActionKind, ActionV1, TargetKind
from cr_rl_adapter import load_policy_checkpoint
from evolution_runtime import own_evolution_states
from execution import Executor
from hero_execution import own_hero_forms, validate_hero_frame
from hero_registry import DIRECT_HERO_CARD_IDS, configured_hero_cards
from native_channel.link import action_fields, check_artifacts, connection
from native_frames import NativeFrameDecoder
from observe_online import Observer, print_loadout
from preflight import check_files
from royaleviser.model import Names
from tower_telemetry import NativeTowerReader, TelemetryUnavailable, player_mode
from native_channel.rotation import rotation


class BoundObserver(Observer):
    """A short reader clock rollback needs independent game-thread confirmation."""
    last_received = None
    last_deck = None

    def receive_player(self, row, received):
        generation = row.get('generation')
        driver = self.driver
        if self.match is None and self.matches and row.get('tick',90)>=90:
            return  # Never attach to a late frame from a completed battle.
        if (self.match and driver.key and type(generation) is int and generation>self.generation):
            driver.invalidate()
            previous = self.match['last_tick']
            tick = row.get('tick')
            if (generation!=self.generation+1 or not row.get('active')
                    or row.get('battle')!=driver.key[1] or type(tick) is not int
                    or abs(tick-previous)>14 or self.last_received is None
                    or not 0<=received-self.last_received<=.7):
                self.finish('battle_changed')
                return
            # Never act on the rollback frame. Preserve only the already
            # submitted request, and only for observation, never to resend it.
            if tick<=previous or 'full_state_error' in row or not row.get('full_state'):
                return
            state = row['full_state']
            if state.get('owner')!=driver.key[2] or state.get('deck')!=self.last_deck:
                self.finish('battle_changed')
                return
            frame = NativeFrameDecoder().convert(row)
            if not driver.fresh(frame,received):
                return
            receipt = driver.link.exchange(frame)
            self.record('clock_recovered',generation=generation,previous_tick=previous,tick=tick,**receipt)
            driver.key = (generation,*driver.key[1:])
            self.generation = self.match['generation'] = generation
        super().receive_player(row,received)
        if self.match and row.get('full_state') and generation==self.generation:
            self.last_received = received
            self.last_deck = row['full_state']['deck']


class Driver:
    def __init__(self, link, reader, record, cards, limit, *, skill_only=False):
        if skill_only and (not link.execute or limit!=1):
            raise ValueError('Single-skill test requires a one-action connection')
        self.skill_only = skill_only
        self.link, self.reader, self.record = link, reader, record
        self.cards, self.limit = cards, limit
        self.names = Names.live()
        self.executor = self.before = self.key = None
        self.checked = self.attempts = 0
        self.inspected = set()
        self.inspect_after = {}
        self.passed = 0
        self.next_inspection = 90

    def invalidate(self):
        if self.executor:
            self.executor.clear('telemetry_unavailable')

    def finish(self):
        if self.executor:
            self.executor.clear('match_end')
        return dict(mode='execute' if self.link.execute else 'validate', checks=self.checked, passed=self.passed,
                    attempts=self.attempts, pending=bool(self.executor and self.executor.inflight),
                    **(self.executor.report() if self.executor else {}))

    def fresh(self, frame, received):
        if not player_mode(frame.meta.get('mode')):
            return False
        if self.reader.error or self.link.stopped():
            raise ConnectionError('Stop requested or reader disconnected')
        clock = self.reader.clock_for_frame(frame, received)
        return (clock and clock['battle']==frame.meta['native_battle']
                and self.reader.observations.empty() and 0<=time.monotonic()-received<=.5)

    def check_timeout(self):
        if self.executor and self.executor.inflight:
            if time.monotonic()-self.executor.inflight.sent_at > self.executor.ACK_HAND_TIMEOUT_SECONDS:
                self.executor.stats['unconfirmed_timeout'] += 1
                raise ConnectionError('Observation timed out. No retry.')

    def observe(self, frame, row, received):
        actor = frame.meta['local_team']
        key = row['generation'], frame.meta['native_battle'], actor
        if self.key and self.key != key:
            raise ConnectionError('Battle changed. Pending requests cancelled.')
        if self.executor is None:
            if frame.tick < 90 or not self.fresh(frame,received):
                return False
            receipt = self.link.exchange(frame)
            self.record('bound',tick=frame.tick,**receipt)
            self.key = key
            self.executor = Executor(actor,self.names,ability_session=self.link.session,ability_cards=self.cards)
        ex = self.executor
        current = ex.inflight
        now = time.monotonic()
        self.check_timeout()
        forms = own_hero_forms(frame,actor,self.names)
        if forms is None or own_evolution_states(frame,actor,self.names) is None:
            raise TelemetryUnavailable('Missing verified loadout')
        carriers = {}
        if forms or DIRECT_HERO_CARD_IDS.intersection(row['full_state']['deck']) or 'hero_runtime' in frame.meta:
            carriers = validate_hero_frame(frame,actor)
        if not self.link.execute and frame.tick >= self.next_inspection and self.fresh(frame,received):
            self.inspect(frame, received, forms, carriers)
        if current:
            if current.plan.action_kind == ActionKind.PLAY_CARD:
                state = row['full_state']
                if state['hand'] != self.before['hand'] or state['cycle'] != self.before['cycle']:
                    if not rotation(self.before,state,current.plan.request['slot']):
                        raise ConnectionError('Unexpected hand change. Stopping.')
            ex.observe(frame,now)
            if not ex.inflight and not frame.game_over:
                self.record('confirmed',id=current.play_id,tick=frame.tick,
                            action=current.plan.action_kind.value,source=current.plan.source_entity)
        if ex.halted or (self.limit and self.attempts >= self.limit):
            return False
        if self.skill_only:
            if len(carriers)==1 and not ex.busy:
                uid,state = next(iter(carriers.items()))
                if (state['available'] and state['charges'] and state['remaining_cooldown_ms']==0
                        and frame.players[actor].elixir_milli>=round(1000*state['elixir_cost'])):
                    self.decide([ActionV1(actor,ActionKind.ACTIVATE_ABILITY,source_entity=uid,
                                 ability_id=state['ability_id'],card_id=state['source_card_id'])],frame,row,received)
            return False
        if ex.queue:
            self.dispatch(frame,row,received)
            return False
        return not ex.busy

    def inspect(self, frame, received, forms, carriers):
        """Check each descriptor once even during policy WAIT. Never queue for play."""
        if self.link.execute:
            raise RuntimeError('Inspection requires a validation-only connection')
        actor = self.executor.actor
        candidates = []
        for uid, state in carriers.items():
            if state['available'] and state['charges'] and state['remaining_cooldown_ms']==0:
                candidates.append(ActionV1(actor,ActionKind.ACTIVATE_ABILITY,source_entity=uid,
                                  ability_id=state['ability_id'],card_id=state['source_card_id']))
        for slot, name in enumerate(frame.players[actor].hand):
            card = self.names.id_of(name)
            if card and card!=28000006:
                meta = {'hero_form_card_id': forms[card].card_id} if card in forms else {}
                candidates.append(ActionV1(actor,ActionKind.PLAY_CARD,hand_slot=slot,card_id=card,
                                  target_kind=TargetKind.GRID,target_grid=(8,8),metadata=meta))
        now = time.monotonic()
        for action in candidates:
            probe = Executor(actor,self.names,ability_session=self.link.session,ability_cards=self.cards)
            probe.plan([action],frame,now)
            plan = probe.ready(frame,received,now)
            if not plan:
                continue
            fields = action_fields(plan,self.names)
            if fields in self.inspected or frame.tick<self.inspect_after.get(fields,0):
                continue
            receipt = self.link.exchange(frame,fields)
            self.next_inspection = frame.tick + 10
            self.checked += 1
            if receipt['result']=='checked':
                self.inspected.add(fields)
                self.passed += 1
            else:
                self.inspect_after[fields] = frame.tick+100
            self.record('validation',test=True,action=action.kind.value,card=action.card_id,
                        slot=action.hand_slot,source=action.source_entity,tick=frame.tick,**receipt)
            break

    def decide(self, actions, frame, row, received):
        if self.skill_only and (len(actions)!=1 or actions[0].kind!=ActionKind.ACTIVATE_ABILITY):
            raise ValueError('Cards are disabled during the single-skill test')
        if self.executor.halted or self.executor.busy or not self.fresh(frame,received):
            return
        self.executor.plan(actions,frame,time.monotonic())
        self.dispatch(frame,row,received)

    def dispatch(self, frame, row, received):
        ex = self.executor
        if not ex.queue or frame.tick<90:
            return
        if not self.fresh(frame,received):
            self.invalidate()
            return
        clock = self.reader.clock_for_frame(frame,received)
        if not clock or clock['battle']!=self.key[1]:
            self.invalidate()
            return
        plan = ex.ready(frame,received,time.monotonic(),clock_tick=clock['tick'])
        if not plan:
            return
        fields = action_fields(plan,self.names)
        if self.link.execute:
            self.attempts += 1
            ident, request = ex.sent(plan,frame,time.monotonic(),clock_tick=clock['tick'])
            self.before = row['full_state']
            self.record('sent',id=ident,action=plan.action_kind.value,request=request,tick=frame.tick,
                        card=fields[1],cost=fields[2],hero_form=plan.hero_form_card_id)
        receipt = self.link.exchange(frame,fields)
        if not self.link.execute:
            self.checked += 1
            self.passed += int(receipt['result']=='checked')
            self.record('validation',action=plan.action_kind.value,tick=frame.tick,card=fields[1],
                        source=plan.source_entity,slot=plan.request.get('slot'),**receipt)
        else:
            ok = receipt['result']=='submitted'
            skill = plan.action_kind == ActionKind.ACTIVATE_ABILITY
            self.record('native_ack',id=ident,ok=ok,**receipt)
            ex.acknowledge(dict(request,name='ability_result' if skill else 'play_result',
                                id=ident,session=self.link.session,ok=ok))
            if ex.halted:
                self.record('paused',reason='three consecutive rejections')
        if receipt['result'] not in ('checked','submitted','hand_changed','form_changed','cost_changed',
                                     'insufficient_elixir','source_gone','controller_changed','not_ready','stale_tick'):
            raise ConnectionError('Native request failed: '+receipt['result'])


def run(cfg, build, execute, limit, seconds, *, skill_only=False, once=False):
    adb_temp = cfg.path('logs')/'.adb-temp'
    adb_temp.mkdir(parents=True,exist_ok=True)
    os.environ['TMP'] = os.environ['TEMP'] = str(adb_temp)
    import torch
    torch.set_num_threads(1)
    loaded = load_policy_checkpoint(cfg.path('checkpoint'),device='cpu')
    cards = configured_hero_cards(cfg.profile['hero_extension'])
    continuous = execute and not limit and not once
    stop = cfg.path('logs')/'stop.request'
    folder = cfg.path('logs')/('independent-'+datetime.now().strftime('%Y%m%d-%H%M%S'))
    folder.mkdir(exist_ok=False,parents=True)
    with socket.socket() as guard:
        if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):
            guard.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        guard.bind(('127.0.0.1',cfg.raw['device']['lock_port']))
        stop.unlink(missing_ok=True)
        # The default eight minutes apply to the match, not the time spent watching.
        deadline = time.monotonic()+seconds if seconds is not None else None
        def stopped():
            return stop.exists() or (deadline is not None and time.monotonic()>=deadline)
        with (folder/'events.jsonl').open('x',encoding='utf-8',buffering=1) as log, \
             (folder/'frames.jsonl').open('x',encoding='utf-8',buffering=1) as frames, \
             connection(cfg,build,execute,stopped) as link:
            def record(kind, **data):
                log.write(json.dumps(dict(kind=kind,host_monotonic=time.monotonic(),**data),
                                     ensure_ascii=False)+'\n')
                if kind in ('bound','validation','native_ack','confirmed','telemetry_wait','paused','error','match_end'):
                    print(kind, data, flush=True)
                if kind=='waiting_for_player':
                    print('AI paused during spectating, replay or unconfirmed mode. Waiting for your next match.',flush=True)
                elif kind=='match_loadout':
                    print_loadout(data['towers'], data['deck'])
                elif kind=='match_start':
                    print(f"Match #{data['number']} detected.",flush=True)
            def save_results():
                temp = folder/'summary.tmp'
                temp.write_text(json.dumps(observer.matches,indent=2),encoding='utf-8')
                temp.replace(folder/'summary.json')
            reader = NativeTowerReader(folder/'towers.jsonl',full_state=True,standalone=True,
                                       experimental_manifest=cfg.root/cfg.profile['readers']['x86_64']['manifest'])
            driver = Driver(link,reader,record,cards,limit,skill_only=skill_only)
            observer = BoundObserver(loaded,record,lambda f:frames.write(json.dumps(f)+'\n'),hero_cards=cards,driver=driver)
            reason = 'stopped'
            connected_at = time.monotonic()
            try:
                reader.start()
                if reader.game_pid!=link.pid:
                    raise ConnectionError('Game restarted during startup')
                record('connected',execute=execute,limit=limit,skill_only=skill_only,continuous=continuous,
                       apk=link.apk,pid=link.pid)
                mode = 'Deploy a hero manually. The AI will try one ready skill without playing cards. ' if skill_only else (
                        'The AI will submit model actions. ' if execute else 'Validation only. No actions will be sent. ')
                print('Connected to the independent native channel. '+mode+
                      ('Start a match manually. ' if continuous else 'Enter the Training Camp manually. ')+
                      'Logs: '+str(folder),flush=True)
                while not stopped():
                    if reader.error:
                        raise ConnectionError(reader.error)
                    driver.check_timeout()
                    try:
                        received,row = reader.observations.get(timeout=.1)
                    except Empty:
                        continue
                    if not link.sequence and row.get('full_state') and time.monotonic()-connected_at>=450:
                        link = driver.link = link.renew_unbound()
                        connected_at = time.monotonic()
                        record('waiting_session_renewed')
                    completed = len(observer.matches)
                    observer.receive(row,received)
                    if len(observer.matches)>completed:
                        save_results()
                        result = observer.matches[-1]
                        if (not continuous or result['end_reason'] not in ('game_over','left_battle')
                                or stopped()):
                            break
                        # Only an ordered end/leave permits changing battle identity.
                        # Keep the reader, generation watermark and model weights.
                        # No executor, request, or hero source survives this boundary.
                        if seconds is None:
                            deadline = None
                        link = link.new_session()
                        connected_at = time.monotonic()
                        driver = Driver(link,reader,record,cards,limit)
                        observer.driver = driver
                        observer.last_received = observer.last_deck = None
                        record('waiting_for_next_match',completed=len(observer.matches))
                        print(f"Match #{len(observer.matches)} ended. Start the next match manually when ready.",flush=True)
                        continue
                    if deadline is None and observer.match is not None:
                        deadline = time.monotonic()+480
                    ex = driver.executor
                    if ex and (ex.halted or (limit and driver.attempts>=limit and not ex.inflight)):
                        reason = 'paused' if ex.halted else 'action_limit'
                        break
            except KeyboardInterrupt:
                reason = 'interrupted'
            except Exception as exc:
                reason = 'error'
                record('error',message=str(exc))
                if not execute and not stopped() and isinstance(exc,ConnectionError):
                    from native_channel.Diagnose import main as diagnose
                    diagnose()
                raise
            finally:
                link.sock.close()
                reader.close()
                observer.finish(reason)
                save_results()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--check',action='store_true',help='offline only')
    mode.add_argument('--check-device',action='store_true',help='verify the validation-only handshake and exit')
    mode.add_argument('--send-one',action='store_true',help='submit at most one model action')
    mode.add_argument('--skill-one',action='store_true',help='manually deploy one hero, test one ready skill')
    mode.add_argument('--play',action='store_true',help='play each manually opened training match')
    parser.add_argument('--once',action='store_true',help='exit after one match')
    parser.add_argument('--seconds',type=int,help='explicit total runtime limit, including waiting')
    args = parser.parse_args(argv)
    if args.seconds is not None and args.seconds<=0:
        parser.error('seconds must be positive')
    cfg = get_config()
    build = (cfg.root / cfg.profile['prepared_apk']).parent
    check_files(cfg,load_model=args.check or args.check_device)
    if args.check:
        report = check_artifacts(cfg,build)
        print('Independent APK and reader OK. SHA-256 '+report['apk'])
        return
    if args.check_device:
        with socket.socket() as guard:
            if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):
                guard.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            guard.bind(('127.0.0.1',cfg.raw['device']['lock_port']))
            with connection(cfg,build,False,lambda:False) as link:
                print(f'Independent APK, device and validation handshake verified. Device {cfg.serial}, PID {link.pid}.')
        return
    single = args.send_one or args.skill_one
    run(cfg,build,args.play or single,1 if single else 0,args.seconds,skill_only=args.skill_one,once=args.once)


if __name__=='__main__':
    main()
