"""Revalidate a target-free hero action against fresh, exact own telemetry."""
import math
from hero_registry import HEROES, source_spec
from tower_telemetry import TelemetryUnavailable
from contracts import TargetKind, UnsupportedFrame
from royaleviser.model import Names

SCHEMA = 'firstlight-abilities/1'
LOADOUT_SCHEMA = 'firstlight-hero-loadout/1'


def own_hero_forms(frame, actor, names):
    """Resolve equipped hero forms by base card ID on the same native frame."""
    meta = getattr(frame, 'meta', None) or {}
    if 'hero_loadout' not in meta:
        return None
    loadout = meta['hero_loadout']
    if (not isinstance(loadout,dict) or loadout.get('schema')!=LOADOUT_SCHEMA or
            type(loadout.get('owner')) is not int or loadout['owner']!=actor or
            type(meta.get('local_team')) is not int or meta['local_team']!=actor or
            not isinstance(loadout.get('battle'),str) or
            not loadout['battle'] or loadout['battle']!=meta.get('native_battle') or
            type(loadout.get('sample_tick')) is not int or loadout['sample_tick']!=frame.tick):
        raise TelemetryUnavailable('Your hero slots are missing or do not match the current battle, seat or tick')
    player = frame.players[actor]
    slots = loadout.get('slots')
    if not player.deck_known or len(player.deck)!=8 or not isinstance(slots,list) or len(slots)>8:
        raise TelemetryUnavailable('Your hero slots require a complete deck')
    forms = {}
    for row in slots:
        if not isinstance(row,dict):
            raise TelemetryUnavailable('Invalid hero slot')
        slot, base, card = row.get('deck_slot'), row.get('base_card_id'), row.get('card_id')
        if (type(slot) is not int or not 0<=slot<8 or type(base) is not int or
                type(card) is not int or names.id_of(player.deck[slot])!=base or base in forms):
            raise TelemetryUnavailable('Hero slot does not match your deck')
        spec = HEROES.get(card)
        if spec is None or spec.base_card_id!=base or spec.form_spell!=row.get('spell'):
            raise UnsupportedFrame(f'Unsupported hero form {row.get("spell")}')
        forms[base] = spec
    return forms


def own_hero_state(frame, actor, source_entity, *, ready=False):
    bound = validate_hero_frame(frame, actor)
    if type(source_entity) is not int or source_entity not in bound:
        raise TelemetryUnavailable('Skill source is dead, missing or ambiguous')
    row = bound[source_entity]
    if ready and (row['phase'] != 'ready' or not row['available'] or
                  not row.get('charges') or row.get('remaining_cooldown_ms') != 0):
        raise TelemetryUnavailable('Hero skill is unavailable')
    return row


def _validate_carrier(frame, actor, row):
    source_entity = row['source_entity']
    units = [u for u in frame.units if u.uid == source_entity and u.team == actor and u.hp > 0]
    if len(units) != 1:
        raise TelemetryUnavailable('Skill source is no longer a live unit on your team')
    unit = units[0]
    spec = source_spec(unit.extra.get('card_id'), unit.name,
                       unit.extra.get('data_id'), unit.extra.get('data_type'))
    if (spec is None or type(row.get('source_card_id')) is not int or
            row['source_card_id'] != spec.card_id or row.get('ability_id') != spec.ability_id or
            type(row.get('controller_slot')) is not int or row['controller_slot'] not in (0, 1)):
        raise TelemetryUnavailable('Skill source or controller changed')
    if spec.base_card_id is not None and (
            (own_hero_forms(frame, actor, Names.live()) or {}).get(spec.base_card_id) != spec):
        raise TelemetryUnavailable('Skill source does not match your equipped heroes')
    cost = row.get('elixir_cost')
    charges, cooldown = row.get('charges'), row.get('remaining_cooldown_ms')
    if (type(cost) not in (int, float) or not math.isfinite(cost) or not 0 <= cost <= 10 or
            type(row.get('available')) is not bool or
            row.get('phase') not in ('ready','exhausted','cooldown','casting','active','unavailable') or
            (charges is not None and (type(charges) is not int or not 0 <= charges <= spec.max_charges)) or
            (cooldown is not None and (type(cooldown) is not int or cooldown < 0))):
        raise TelemetryUnavailable('Skill cost or availability is unknown')
    if row['available'] and (row['phase'] != 'ready' or charges == 0 or cooldown not in (None,0)):
        raise TelemetryUnavailable('Skill availability conflicts with the hero phase')


def validate_hero_frame(frame,actor):
    """Also gate queued ordinary plays when champion telemetry becomes unknown."""
    snapshot=getattr(frame,'meta',{}).get('hero_runtime')
    if not isinstance(snapshot,dict) or snapshot.get('schema')!=SCHEMA:
        raise TelemetryUnavailable('Hero state is missing. Queued actions are on hold')
    tick=snapshot.get('sample_tick')
    if (type(tick) is not int or not 0<=frame.tick-tick<=2 or
        snapshot.get('frame_tick')!=frame.tick or type(snapshot.get('owner')) is not int or snapshot.get('owner')!=actor or
        not frame.meta.get('native_battle') or snapshot.get('battle')!=frame.meta.get('native_battle')):
        raise TelemetryUnavailable('Hero state is stale or belongs to another match')
    rows=snapshot.get('states')
    if not isinstance(rows,list) or not all(isinstance(r,dict) for r in rows):
        raise TelemetryUnavailable('Invalid list of hero states')
    sources={u.uid:u.extra['card_id'] for u in frame.units if u.team==actor and u.hp>0 and
             source_spec(u.extra.get('card_id'),u.name,u.extra.get('data_id'),u.extra.get('data_type'))}
    bound={}
    by_card={}
    slots=set()
    for row in rows:
        source=row.get('source_entity')
        if type(source) is not int or source in bound or source not in sources:
            raise TelemetryUnavailable('Live heroes do not match the reported skill states')
        _validate_carrier(frame,actor,row)
        if sources[source] in by_card or row['controller_slot'] in slots:
            raise TelemetryUnavailable('Found multiple skill sources for the same card or controller')
        by_card[sources[source]]=source
        slots.add(row['controller_slot'])
        bound[source]=row
    non_carriers=snapshot.get('non_carriers',[])
    if not isinstance(non_carriers,list):
        raise TelemetryUnavailable('Invalid skill source record for duplicate heroes')
    known=set(bound)
    for row in non_carriers:
        if not isinstance(row,dict):
            raise TelemetryUnavailable('Invalid skill source record for duplicate heroes')
        source,card,carrier=(row.get(key) for key in ('source_entity','source_card_id','controller_source_entity'))
        if (type(source) is not int or type(card) is not int or
                source in known or sources.get(source)!=card):
            raise TelemetryUnavailable('Skill source record for duplicate heroes does not match live units')
        if 'superseded_by' in row:
            successor=row['superseded_by']
            if ('controller_source_entity' in row or card in by_card or
                    type(successor) is not int or successor<=0 or
                    any(u.uid==successor and u.hp!=0 for u in frame.units)):
                raise TelemetryUnavailable('Skill handover for duplicate heroes conflicts with the current field')
        elif type(carrier) is not int or by_card.get(card)!=carrier:
            raise TelemetryUnavailable('Older hero does not reference the unique skill source for this card')
        known.add(source)
    if known!=sources.keys():
        raise TelemetryUnavailable('Live heroes do not match the reported skill states')
    return bound


def ability_request(action, frame, actor):
    row = own_hero_state(frame, actor, action.source_entity, ready=True)
    spec = HEROES[row['source_card_id']]
    if (action.owner != actor or action.ability_id != spec.ability_id or
            action.card_id not in (None, spec.card_id) or action.target_kind!=TargetKind.NONE or action.target_grid is not None or
            action.target_entity is not None):
        raise TelemetryUnavailable('Model action does not match the target-free hero skill')
    request = {'kind': 'activate_ability', 'owner': actor, 'source_entity': action.source_entity,
        'source_card_id': spec.card_id, 'controller_slot': row['controller_slot'],
        'ability_id': spec.ability_id, 'battle': frame.meta['native_battle'], 'tick': frame.tick}
    if spec.max_charges>1:
        request['expected_charges']=row['charges']
    return request,row


def confirms_activation(request, charges_before, state):
    """A native ACK alone never proves execution; require a source transition.

    Finite charge consumption is evidence even when the next charge is cooling
    down. The caller enforces a later tick in the same battle.
    """
    return (all(state.get(k) == request[k] for k in
                ('source_entity','source_card_id','ability_id','controller_slot')) and
            type(charges_before) is int and type(state.get('charges')) is int and
            state['charges'] == charges_before-1 and state['phase'] in ('exhausted','active','cooldown'))


def confirms_transformation(request, frame, actor):
    spec=HEROES[request['source_card_id']]
    name=spec.transformed_successor
    if name is None or (own_hero_forms(frame,actor,Names.live()) or {}).get(spec.base_card_id)!=spec:
        return False
    return any(u.uid==request['source_entity'] and u.team==actor and u.hp>0 and u.name==name and
               u.extra.get('card_id')==spec.card_id and u.extra.get('data_type')==34 and
               u.extra.get('data_id')==spec.characters[name] for u in frame.units)
