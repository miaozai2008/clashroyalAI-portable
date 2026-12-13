"""Fresh-frame action queue with one acknowledged card play in flight."""
from collections import Counter, deque
from dataclasses import dataclass

from contracts import ActionKind, UnsupportedFrame, play_request
from evolution_runtime import EvolutionState, own_evolution_states
from hero_execution import own_hero_forms
from hero_registry import HEROES
from tower_telemetry import TelemetryUnavailable


@dataclass
class PlannedPlay:
    request: dict
    card_name: str
    cost_milli: int
    origin_tick: int
    due_tick: int
    deadline_tick: int
    created_at: float
    action_kind: ActionKind = ActionKind.PLAY_CARD
    source_entity: int | None = None
    charges_before: int | None = None
    evolution: EvolutionState | None = None
    evolution_battle: str | None = None
    hero_form_card_id: int | None = None
    hero_loadout_battle: str | None = None


@dataclass
class InFlight:
    play_id: int
    plan: PlannedPlay
    sent_tick: int
    sent_at: float
    acknowledged: bool = False
    hand_changed: bool = False
    ability_changed: bool = False
    initial_hero_entities: frozenset[int] = frozenset()
    hero_source_entity: int | None = None
    hero_form_deployed: bool = False


class Executor:
    MAX_PLAN_AGE_TICKS = 40
    MAX_PLAN_AGE_SECONDS = 2.0
    MAX_CAPTURE_AGE_SECONDS = 1.5
    ACK_HAND_TIMEOUT_SECONDS = 3.0

    def __init__(self, actor, names, *, ability_session=None, ability_cards=None):
        self.actor, self.names = actor, names
        self.queue = deque()
        self.inflight = None
        self.stats = Counter()
        self.dropped = Counter()
        self.consecutive_failures = 0
        self.next_id = 1
        self.halted = False
        if ability_session is not None and (type(ability_session) is not int or not 0<ability_session<=0xffffffff):
            raise ValueError('Ability execution requires a negotiated native session')
        self.ability_session = ability_session
        from hero_registry import VALIDATED_CARDS
        self.ability_cards = frozenset(VALIDATED_CARDS if ability_cards is None else ability_cards)

    @property
    def busy(self):
        return bool(self.queue or self.inflight)

    def clear(self, reason):
        self.dropped[reason] += len(self.queue)
        self.queue.clear()

    def plan(self, actions, frame, now):
        if self.busy or self.halted:
            return
        for action in actions:
            if action.owner != self.actor:
                raise UnsupportedFrame('policy action belongs to another seat')
            if action.kind == ActionKind.ACTIVATE_ABILITY:
                if self.ability_session is None:
                    raise UnsupportedFrame('native ability execution has not been negotiated')
                from hero_execution import ability_request
                request, state = ability_request(action, frame, self.actor)
                due=frame.tick+max(0,int(action.execute_offset_ticks))
                if due>frame.tick+self.MAX_PLAN_AGE_TICKS:
                    self.dropped['delay_outside_live_window']+=1
                    continue
                from hero_registry import HEROES
                if request['source_card_id'] not in self.ability_cards:
                    raise UnsupportedFrame('Hero is outside the negotiated/validated card set')
                self.queue.append(PlannedPlay(request,HEROES[request['source_card_id']].name,round(state['elixir_cost']*1000),
                    frame.tick,due,frame.tick+self.MAX_PLAN_AGE_TICKS,now,
                    ActionKind.ACTIVATE_ABILITY,action.source_entity,state['charges']))
                continue
            request = play_request(action, frame.tick)
            if request is None:
                continue
            slot = request['slot']
            if not 0 <= slot < 4 or not 0 <= request['x'] < 18000 or not 0 <= request['y'] < 32000:
                raise UnsupportedFrame('policy card target is outside the game interface')
            hand = frame.players[self.actor].hand
            name = hand[slot]
            if self.names.id_of(name) != action.card_id:
                self.dropped['decision_hand_mismatch'] += 1
                continue
            face = self.names.face_of(name)
            if face is None or face.cost is None or face.cost < 0:
                raise UnsupportedFrame(f'unknown live card cost: {name}')
            due = frame.tick + max(0, int(action.execute_offset_ticks))
            if due > frame.tick + self.MAX_PLAN_AGE_TICKS:
                self.dropped['delay_outside_live_window'] += 1
                continue
            evolutions = own_evolution_states(frame, self.actor, self.names)
            evolution = evolutions.get(action.card_id) if evolutions is not None else None
            if 'evolution_ready' in action.metadata and (
                    evolution is None or action.metadata['evolution_ready'] is not evolution.ready):
                self.dropped['decision_evolution_mismatch'] += 1
                continue
            hero_forms = own_hero_forms(frame,self.actor,self.names)
            hero = (hero_forms or {}).get(action.card_id)
            hero_id = hero.card_id if hero else None
            if hero and (self.ability_session is None or hero_id not in self.ability_cards or evolution):
                raise UnsupportedFrame('Hero form failed capability negotiation or shares a slot with an evolution')
            if action.metadata.get('hero_form_card_id') != hero_id:
                self.dropped['decision_hero_form_mismatch'] += 1
                continue
            battle = frame.meta['native_battle'] if evolutions is not None else None
            hero_battle = frame.meta['native_battle'] if hero_forms is not None else None
            self.queue.append(PlannedPlay(request, name, face.cost * 1000,
                frame.tick, due, frame.tick + self.MAX_PLAN_AGE_TICKS, now,
                evolution=evolution, evolution_battle=battle,
                hero_form_card_id=hero_id, hero_loadout_battle=hero_battle))
        self.queue = deque(sorted(self.queue, key=lambda p: p.due_tick))

    def observe(self, frame, now):
        if frame.game_over:
            self.clear('game_over')
            self.inflight = None
            return
        current = self.inflight
        if current is None:
            return
        player = frame.players[self.actor]
        if current.plan.action_kind == ActionKind.ACTIVATE_ABILITY:
            from hero_execution import own_hero_state, confirms_activation, confirms_transformation
            request=current.plan.request
            if frame.tick>current.sent_tick and frame.meta.get('native_battle')==request['battle']:
                try:
                    state=own_hero_state(frame,self.actor,current.plan.source_entity)
                    current.ability_changed |= confirms_activation(request,current.plan.charges_before,state)
                except (TelemetryUnavailable, UnsupportedFrame):
                    try:
                        current.ability_changed |= confirms_transformation(request,frame,self.actor)
                    except (TelemetryUnavailable, UnsupportedFrame):
                        pass
        elif player.hand_known:
            slot = current.plan.request['slot']
            if current.plan.evolution_battle is None:
                current.hand_changed |= player.hand[slot] != current.plan.card_name
            elif (frame.tick > current.sent_tick and player.hand[slot] != current.plan.card_name):
                try:
                    state = self._current_evolution(frame, current.plan)
                except (TelemetryUnavailable, UnsupportedFrame):
                    pass
                else:
                    initial = current.plan.evolution
                    if initial is None:
                        current.hand_changed |= state is None
                    elif state is not None:
                        expected = 0 if initial.ready else initial.progress + 1
                        current.hand_changed |= (
                            state.deck_slot == initial.deck_slot and state.form == initial.form and
                            state.required == initial.required and state.progress == expected)
        if (current.plan.hero_form_card_id is not None and frame.tick>current.sent_tick and
                not current.hero_form_deployed and self._hero_form_matches(frame,current.plan)):
            card=current.plan.hero_form_card_id
            deployed=self._hero_deployments(frame,card)-current.initial_hero_entities
            if deployed and (HEROES[card].deployments or len(deployed)==1):
                current.hero_form_deployed=True
                if len(deployed)==1 and not HEROES[card].deployments:
                    current.hero_source_entity=deployed.pop()
        if current.acknowledged and self._confirmed(current):
            self._complete(current)
        elif now - current.sent_at > self.ACK_HAND_TIMEOUT_SECONDS:
            self.stats['unconfirmed_timeout'] += 1
            self._failed()

    def acknowledge(self, event):
        current = self.inflight
        if current is None or event.get('id') != current.play_id:
            return
        if current.plan.action_kind == ActionKind.ACTIVATE_ABILITY:
            request=current.plan.request
            if (event.get('name')!='ability_result' or event.get('session')!=self.ability_session or
                any(event.get(key)!=request[key] for key in (
                    'source_entity','source_card_id','controller_slot','battle','ability_id'))):
                return
        if event.get('ok'):
            if current.acknowledged:
                return
            current.acknowledged = True
            self.stats['accepted'] += 1
            if self._confirmed(current):
                self._complete(current)
        else:
            self.stats['rejected'] += 1
            self._failed()

    @staticmethod
    def _confirmed(current):
        if current.plan.action_kind==ActionKind.ACTIVATE_ABILITY:
            return current.ability_changed
        return current.hand_changed and (
            current.plan.hero_form_card_id is None or current.hero_form_deployed)

    def _complete(self,current):
        key='ability_confirmed' if current.plan.action_kind==ActionKind.ACTIVATE_ABILITY else 'hand_confirmed'
        self.stats[key]+=1
        if current.plan.evolution is not None:
            key = 'evolution_confirmed' if current.plan.evolution.ready else 'evolution_charge_confirmed'
            self.stats[key] += 1
        if current.plan.hero_form_card_id is not None:
            self.stats['hero_form_confirmed'] += 1
        self.consecutive_failures=0
        self.inflight=None

    def _failed(self):
        self.inflight = None
        self.clear('prior_play_failed')
        self.consecutive_failures += 1
        self.halted = self.consecutive_failures >= 3

    def _current_evolution(self, frame, plan):
        states = own_evolution_states(frame, self.actor, self.names)
        if states is None or frame.meta.get('native_battle') != plan.evolution_battle:
            raise TelemetryUnavailable('Missing evolution progress for the current match')
        return states.get(self.names.id_of(plan.card_name))

    def _hero_form_matches(self, frame, plan):
        try:
            forms = own_hero_forms(frame,self.actor,self.names)
        except (TelemetryUnavailable, UnsupportedFrame):
            return False
        if (forms is None or frame.meta.get('native_battle')!=plan.hero_loadout_battle):
            return False
        spec = forms.get(self.names.id_of(plan.card_name))
        return (spec.card_id if spec else None) == plan.hero_form_card_id

    def _hero_deployments(self, frame, card_id):
        spec=HEROES[card_id]
        # 16.635.1 can tag both the hero barrel and its barbarian with the
        # base spell ID. This alias is for deployment evidence only. The
        # equipped form and exact deployment identity are still required.
        deployment_ids = (card_id, spec.base_card_id) if card_id == 203000107 else (card_id,)
        units={u.uid for u in frame.units if u.team==self.actor and u.hp>0 and
               u.extra.get('card_id') in deployment_ids and
               spec.matches_deployment(u.name,u.extra.get('data_id'),u.extra.get('data_type'))}
        if any(data_type==10 for _,data_type in spec.deployments):
            units.update(row['uid'] for row in frame.meta.get('public_objects',[])
                         if row['owner']==self.actor and row['card_id'] in deployment_ids and row.get('terminal')!=1
                         and spec.matches_deployment(row['name'],row['data_id'],row['data_type']))
        return units

    def ready(self, frame, captured_at, now, *, clock_tick=None):
        if self.inflight or self.halted or frame.game_over:
            return None
        if now - captured_at > self.MAX_CAPTURE_AGE_SECONDS:
            return None
        tick = frame.tick if clock_tick is None else clock_tick
        if not frame.tick <= tick <= frame.tick + 14:
            return None
        player = frame.players[self.actor]
        if not player.hand_known or not player.elixir_known:
            return None
        while self.queue:
            p = self.queue[0]
            if tick > p.deadline_tick or now - p.created_at > self.MAX_PLAN_AGE_SECONDS:
                self.queue.popleft(); self.dropped['expired'] += 1
                continue
            if p.action_kind==ActionKind.ACTIVATE_ABILITY:
                from hero_execution import own_hero_state
                try:
                    state=own_hero_state(frame,self.actor,p.source_entity,ready=True)
                    valid=(frame.meta.get('native_battle')==p.request['battle'] and
                        state['source_card_id']==p.request['source_card_id'] and
                        state['ability_id']==p.request['ability_id'] and
                        state['controller_slot']==p.request['controller_slot'] and
                        state['charges']==p.charges_before and
                        round(state['elixir_cost']*1000)==p.cost_milli)
                except (TelemetryUnavailable, UnsupportedFrame):
                    valid=False
                if not valid:
                    self.queue.popleft(); self.dropped['ability_state_changed']+=1
                    continue
            elif player.hand[p.request['slot']] != p.card_name:
                self.queue.popleft(); self.dropped['hand_changed'] += 1
                continue
            else:
                meta = getattr(frame,'meta',None) or {}
                if (p.hero_loadout_battle is not None or 'hero_loadout' in meta) and not self._hero_form_matches(frame,p):
                    self.queue.popleft(); self.dropped['hero_loadout_changed'] += 1
                    continue
                if p.evolution_battle is not None or 'evolution_runtime' in meta:
                    try:
                        valid = self._current_evolution(frame, p) == p.evolution
                    except (TelemetryUnavailable, UnsupportedFrame):
                        valid = False
                    if not valid:
                        self.queue.popleft(); self.dropped['evolution_state_changed'] += 1
                        continue
            if tick < p.due_tick or player.elixir_milli < p.cost_milli:
                return None
            return self.queue.popleft()
        return None

    def sent(self, plan, frame, now, *, clock_tick=None):
        play_id = self.next_id
        self.next_id += 1
        tick = frame.tick if clock_tick is None else clock_tick
        self.inflight = InFlight(play_id, plan, tick, now)
        if plan.hero_form_card_id is not None:
            self.inflight.initial_hero_entities = frozenset(self._hero_deployments(frame,plan.hero_form_card_id))
        self.stats['sent'] += 1
        # This protocol's tick is a freshness reference, not a future execution tick.
        return play_id, {**plan.request, 'tick': int(tick)}

    def report(self):
        return {'actions': dict(self.stats), 'dropped': dict(self.dropped),
                'halted': self.halted, 'queued': len(self.queue)}
