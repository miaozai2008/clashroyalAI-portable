"""Validate same-frame, actor-only evolution telemetry from the native reader."""
from dataclasses import dataclass
from functools import cache

from contracts import UnsupportedFrame
from tower_telemetry import TelemetryUnavailable

EVOLUTION_SCHEMA = 'firstlight-evolution/1'


@dataclass(frozen=True)
class EvolutionState:
    deck_slot: int
    card_id: int
    form: str
    progress: int
    required: int

    @property
    def ready(self):
        return self.progress == self.required


@cache
def _supported_forms():
    from cr_ai.env import tables

    result = {}
    for spec in tables._read_gz_json('card_specs.json.gz')['specs']:
        evolution = spec.get('evolution')
        if not evolution:
            continue
        form = spec['attributes'].get('resolved_evolution_form') or {}
        # The live masks and Executor use the base card cost. Mirror additionally
        # requires the game's effective card and cost for each individual play.
        if (spec['card_id'] != 28000006 and form.get('ManaCost') == spec['elixir_cost']
                and tables.card_id(evolution['base_form_id']) > tables.UNK):
            result[spec['card_id']] = form.get('Name')
    return result


def own_evolution_states(frame, actor, names):
    """Return equipped slots by base card ID. Absent schema means a legacy frame."""
    meta = getattr(frame, 'meta', None) or {}
    if 'evolution_runtime' not in meta:
        return None
    raw = meta['evolution_runtime']
    if (not isinstance(raw, dict) or raw.get('schema') != EVOLUTION_SCHEMA or
            type(raw.get('owner')) is not int or raw['owner'] != actor or
            type(meta.get('local_team')) is not int or meta['local_team'] != actor or
            not isinstance(raw.get('battle'), str) or not raw['battle'] or
            raw['battle'] != meta.get('native_battle') or
            type(raw.get('sample_tick')) is not int or raw['sample_tick'] != frame.tick):
        raise TelemetryUnavailable('Your evolution state is missing or does not match the current battle, seat or tick')
    player = frame.players[actor]
    deck = tuple(names.id_of(name) for name in player.deck)
    slots = raw.get('slots')
    if (not player.deck_known or len(deck) != 8 or None in deck or len(set(deck)) != 8 or
            not isinstance(slots, list) or len(slots) > 8):
        raise TelemetryUnavailable('Your evolution state requires a complete deck')
    states = {}
    for row in slots:
        if not isinstance(row, dict):
            raise TelemetryUnavailable('Invalid evolution slot')
        slot, card = row.get('deck_slot'), row.get('card_id')
        form, progress, required = row.get('form'), row.get('progress'), row.get('required')
        if (type(slot) is not int or not 0 <= slot < 8 or type(card) is not int or
                deck[slot] != card or card in states or not isinstance(form, str) or not form or
                type(progress) is not int or type(required) is not int or
                not 0 <= progress <= required <= 16 or required == 0):
            raise TelemetryUnavailable('Invalid evolution slot, card or cycle progress')
        if _supported_forms().get(card) != form:
            raise UnsupportedFrame(f'Unsupported evolution in 16.635.1 - {form}')
        states[card] = EvolutionState(slot, card, form, progress, required)
    return states
