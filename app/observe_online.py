"""Observe a user-opened match through the external reader and run cr-rl-public."""
import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
from queue import Empty
import socket
import time

from contracts import CARD_NAMES, UnsupportedFrame
from cr_rl_adapter import CrRlPolicy, load_policy_checkpoint
from evolution_runtime import own_evolution_states
from hero_execution import own_hero_forms
from hero_registry import DIRECT_HERO_CARD_IDS, VALIDATED_CARDS, configured_hero_cards
from native_frames import NativeFrameDecoder, NativeFrameUnavailable, redact_frame
from preflight import check_reader_device
from tower_telemetry import NativeTowerReader, TERMINAL_SCHEMA, TelemetryUnavailable, select_snapshot, player_mode


TOWER_LABELS = {
    'KingTower': 'King Tower', 'ChefTowerKing': 'King Tower (Royal Chef)',
    'PrincessTower': 'Tower Princess', 'DaggerDuchess': 'Dagger Duchess',
    'ChefTower': 'Royal Chef', 'Cannoneer': 'Cannoneer',
}


def match_loadout(frame, names):
    """Describe the local seat without guessing missing form information."""
    actor = frame.meta['local_team']
    towers = [TOWER_LABELS.get(u.name, u.name) for kind in (2, 3)
              for u in frame.units if u.team == actor and u.kind == kind]

    def equipped(resolve):
        try:
            return resolve(frame, actor, names) or {}
        except (TelemetryUnavailable, UnsupportedFrame):
            # The policy independently validates these slots before acting.
            return {}

    heroes = equipped(own_hero_forms)
    evolutions = equipped(own_evolution_states)
    deck = []
    for name in frame.players[actor].deck:
        card = names.id_of(name)
        label = CARD_NAMES[card][1] if card in CARD_NAMES else name
        if card in heroes or card in DIRECT_HERO_CARD_IDS:
            label += ' [Hero]'
        if card in evolutions:
            label += ' [Evo]'
        deck.append(label)
    return dict(towers=towers, deck=deck)


def print_loadout(towers, deck):
    labels = [f'{name} x{count}' if count > 1 else name
              for name, count in Counter(towers).items()]
    print('Your towers: ' + ' | '.join(labels), flush=True)
    print('Your deck: ' + ' | '.join(deck), flush=True)


class Observer:
    """Keep each generation's frames and terminal on the same ordered stream."""

    def __init__(self, loaded, record, write_frame, *, sample=False, temperature=1.0, hero_cards=VALIDATED_CARDS,
                 driver=None):
        self.driver = driver
        self.loaded = loaded
        self.sample = bool(sample)
        self.temperature = float(temperature)
        self.hero_cards = hero_cards
        self.record = record
        self.write_frame = write_frame
        self.generation = 0
        self.match = None
        self.matches = []
        self.last_error = None
        self.waiting_for_player = False

    def finish(self, reason, terminal=None):
        if self.match is None:
            return
        if self.driver:
            self.match['execution'] = self.driver.finish()
        result = {**self.match, 'end_reason': reason, 'terminal': terminal}
        self.record('match_end', **result)
        self.matches.append(result)
        self.match = None
        if self.policy and self.policy.session:
            self.policy.session.end_episode()

    def receive(self, row, received):
        state = row.get('full_state')
        generation = row.get('generation')
        if type(generation) is int and generation<self.generation:
            return
        invalid = (state is not None and (
            not isinstance(state,dict) or not player_mode(state.get('mode'))
            or type(state.get('owner')) is not int or state['owner'] not in (0,1)))
        if (row.get('kind')=='view_mode' or invalid or
                (row.get('active') and 'mode' in row and not player_mode(row['mode']))):
            if not self.waiting_for_player:
                self.record('waiting_for_player',reason=row.get('reason','not_playing'))
            self.waiting_for_player = True
            if type(generation) is int:
                self.generation=max(self.generation,generation)
            if self.driver:
                self.driver.invalidate()
            if self.match:
                self.finish('left_battle')
            return
        if self.waiting_for_player:
            if not state or type(generation) is not int or generation<=self.generation:
                return
            self.waiting_for_player=False
        if self.driver and not self.match and not state:
            return
        self.receive_player(row,received)

    def receive_player(self, row, received):
        generation = row.get('generation')
        if type(generation) is not int or generation <= 0:
            raise TelemetryUnavailable('Invalid battle generation from the reader')
        if row.get('kind') == 'battle_terminal':
            tick, raw, winner = row.get('tick'), row.get('world_result_raw'), row.get('winner')
            if (row.get('schema') != TERMINAL_SCHEMA or type(tick) is not int or tick < 0 or
                type(raw) is not int or (winner is not None and type(winner) is not int) or
                winner != (raw if raw in (0, 1) else None)):
                raise TelemetryUnavailable('Invalid terminal frame from the reader')
            if generation == self.generation and self.match and tick >= self.match['last_tick']:
                self.finish('game_over', {'tick': tick, 'winner': winner, 'world_result_raw': raw})
            return
        if not row.get('active'):
            if generation == self.generation:
                self.finish('left_battle')
            return
        if generation < self.generation or (generation == self.generation and self.match is None):
            return
        tick = row['tick']
        if generation > self.generation:
            interrupted = self.match is not None
            self.finish('battle_changed')
            if self.driver and interrupted:
                return
            self.generation = generation
            self.decoder = NativeFrameDecoder()
            self.policy = None
            self.actor = None
            self.deck = None
            self.next_decision = -1
            self.last_error = None
            self.match = {'number': len(self.matches)+1, 'generation': generation,
                          'first_tick': tick, 'last_tick': tick, 'frames': 0, 'decisions': 0}
            self.record('match_start', **self.match)
        if tick < self.match['last_tick']:
            return
        self.match['last_tick'] = tick

        try:
            if 'full_state_error' in row:
                raise NativeFrameUnavailable(row['full_state_error'])
            frame = self.decoder.convert(row)
            actor = frame.meta['local_team']
            if self.actor is not None and actor != self.actor:
                if self.driver:
                    raise ConnectionError('Local seat changed during execution')
                raise UnsupportedFrame('Local seat changed during the match')
            self.actor = actor
            self.match['actor'] = actor
            if self.match['frames'] == 0:
                self.record('match_loadout', number=self.match['number'],
                            **match_loadout(frame, self.decoder.names))
            self.match['frames'] += 1
            self.match['last_live_crowns'] = frame.crowns
            self.write_frame(redact_frame(frame, actor))
            self.record('observation', generation=generation, tick=tick, captured_at=received)
            if self.policy is not None:
                self.policy.observe_public_combat(frame)
            if self.driver and not self.driver.observe(frame, row, received):
                return
            if tick < self.next_decision:
                return
            if frame.meta.get('tower_runtime') is None:
                try:
                    frame.meta['tower_runtime'] = select_snapshot([(received,row)],frame,received,time.monotonic())
                except TelemetryUnavailable:
                    frame.meta['tower_runtime'] = None
            if self.policy is None:
                self.policy = CrRlPolicy(self.loaded, actor, sample=self.sample,
                                         temperature=self.temperature, hero_cards=self.hero_cards)
            started = time.monotonic()
            decision = self.policy.step(frame)
            self.deck = self.policy.deck
            if decision is not None:
                ended = time.monotonic()
                actions = decision.decoded.actions
                self.next_decision = tick+max(5,max((a.next_decision_ticks for a in actions),default=5))
                self.match['decisions'] += 1
                extra = {'value': decision.value} if hasattr(decision, 'value') else {}
                self.record('decision', generation=generation, tick=tick,
                    inference_ms=1000*(ended-started), frame_age_ms=1000*(ended-received),
                    tower_runtime=frame.meta.get('tower_runtime'),
                    actions=[a.to_dict() for a in actions], **extra)
                if self.driver:
                    self.driver.decide(actions, frame, row, received)
            self.last_error = None
        except (NativeFrameUnavailable, TelemetryUnavailable, UnsupportedFrame) as error:
            if self.driver:
                self.driver.invalidate()
            if self.last_error != str(error):
                self.last_error = str(error)
                self.record('telemetry_wait', generation=generation, tick=tick, reason=self.last_error)


def main(cfg, argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--seconds', type=int, default=0)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--experimental-reader-manifest', type=Path)
    parser.add_argument('--sample', action='store_true', help='enable stochastic action sampling (default: argmax)')
    parser.add_argument('--temperature', type=float, default=1.0, help='sampling temperature when --sample is set')
    args = parser.parse_args(argv)
    if args.seconds < 0:
        parser.error('--seconds must be nonnegative')
    if args.temperature <= 0:
        parser.error('--temperature must be positive')
    abi = cfg.raw['device']['expected_abi']
    manifest = args.experimental_reader_manifest
    if manifest is None:
        relative = cfg.profile.get('observer_readers', {}).get(abi)
        if relative is None:
            raise ValueError('No independent reader bundled for this device ABI')
        manifest = cfg.root / relative

    with socket.socket() as guard:
        if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):
            guard.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        try:
            guard.bind(('127.0.0.1',cfg.raw['device']['lock_port']))
        except OSError as error:
            raise RuntimeError('Another online AI process is already running') from error
        check_reader_device(cfg, connect=True)
        import torch
        torch.set_num_threads(1)
        print('Loading policy model...',flush=True)
        loaded = load_policy_checkpoint(cfg.path('checkpoint'),device='cpu')
        print('Loaded model: ' + loaded.checkpoint_id,flush=True)
        stop = cfg.path('logs')/'stop.request'
        stop.unlink(missing_ok=True)
        folder = args.output or cfg.path('logs')/('observe-'+datetime.now().strftime('%Y%m%d-%H%M%S'))
        folder.mkdir(parents=True,exist_ok=False)
        reader = NativeTowerReader(folder/'towers.jsonl', full_state=True,
                                  experimental_manifest=manifest, standalone=True)
        with (folder/'events.jsonl').open('x',encoding='utf-8',buffering=1) as events, \
             (folder/'frames.jsonl').open('x',encoding='utf-8',buffering=1) as frames:
            def record(kind, **body):
                events.write(json.dumps({'kind':kind,'host_monotonic':time.monotonic(),**body},
                                        ensure_ascii=False)+'\n')
                if kind=='match_start':
                    print(f"Observing match #{body['number']}.",flush=True)
                elif kind=='match_loadout':
                    print_loadout(body['towers'], body['deck'])
                elif kind=='waiting_for_player':
                    print('Waiting for your next match. The AI skips replays and spectator mode.',flush=True)
                elif kind=='match_end':
                    print(f"Finished observing match #{body['number']} ({body['end_reason']}).",flush=True)
            observer = Observer(loaded,record,lambda frame: frames.write(json.dumps(frame,ensure_ascii=False)+'\n'),
                                sample=args.sample,temperature=args.temperature,
                                hero_cards=configured_hero_cards(cfg.profile.get('hero_extension',{})))
            reason = 'normal'
            try:
                reader.start()
                record('input_source', source='firstlight-native/1', terminal_schema=TERMINAL_SCHEMA)
                print('Read-only observer ready. Start a match manually.',flush=True)
                started = time.monotonic()
                while True:
                    if stop.exists():
                        reason = 'stop_requested'
                        break
                    if args.seconds and time.monotonic()-started >= args.seconds:
                        reason = 'runtime_limit'
                        break
                    try:
                        received,row = reader.observations.get(timeout=.1)
                    except Empty:
                        if reader.error:
                            reason = 'reader_disconnected'
                            raise TelemetryUnavailable(reader.error)
                        continue
                    observer.receive(row,received)
                    if args.once and observer.matches:
                        break
            except KeyboardInterrupt:
                reason = 'keyboard_interrupt'
            except Exception:
                if reason == 'normal':
                    reason = 'error'
                raise
            finally:
                try:
                    reader.close()
                finally:
                    observer.finish(reason)
                    (folder/'summary.json').write_text(json.dumps({
                        'mode':'observe','input_source':'firstlight-native/1',
                        'stop_reason':reason,'matches':observer.matches,
                    },ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print('Observation logs: '+str(folder),flush=True)
    return 0
