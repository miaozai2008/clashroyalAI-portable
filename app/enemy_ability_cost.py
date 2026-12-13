"""Debit estimated elixir only for publicly observed active ability effects."""
from collections import deque
from dataclasses import dataclass
from functools import lru_cache
import gzip
import json
from pathlib import Path

from hero_registry import HEROES, HeroSpec, source_spec


# These effects belong to the activation path in the pinned card logic.
# Persistent passive effects, death spawns, and ordinary attacks are excluded.
BUFF_MARKERS = {
    26000072: 'ArcherQueenRapid',
    26000074: 'GoldenKnightCharge',
    26000099: 'goblinstein_doctor_aura',
    26000103: 'BossBandit_ability_buff',
    203000000: 'Knight_hero_AbilitySelfBuff',
    203000011: 'ValkyrieHero_Charge',
    203000017: 'WizardHeroAbilityBuff',
    203000034: 'BowlerHero_ability_buff',
    203000039: 'MegaMinion_hero_Damage_Buff',
    203000042: 'ElectroWizardHero_Ability_Buff',
    203000062: 'EliteArcherHero_Ability_Buff',
    203000076: 'BerserkerHero_buff',
}
OBJECT_MARKERS = {
    ('MightyMinerBomb', 35): 26000065,
    ('SkeletonKingGraveyard', 22): 26000069,
    ('Deflect', 22): 26000077,
    ('DummySpawnLittlePrinceGuard', 22): 26000093,
    ('ChampionGuard', 34): 26000093,
    ('Goblin_dummy', 34): 203000002,
    ('GiantHero_LandingAEO', 22): 203000003,
    ('BalloonHero_Skeletrooper_Projectile', 10): 203000006,
    ('SkeletonTrooper', 34): 203000006,
    ('Musketeer_hero_DummyBuilding', 35): 203000014,
    ('MusketeerTurret', 35): 203000014,
    ('IceWizardHero_FreezeAeo_Dummy', 22): 203000023,
    ('IceWizardHero_IceCube', 34): 203000023,
    ('IceGolemiteHero_Damage_AEO', 22): 203000038,
    ('BarbLogHeroProjectileReRolling', 10): 203000107,
}
TRANSFORM_MARKERS = {
    203000017: 'WizardHero_air',
    203000027: 'DarkPrinceHero_Walking',
    203000076: 'BerserkerHero_BearForm',
    203000088: 'TombstoneHero_Monster_Active',
}
MINI_PEKKA = 203000018
MARKER_CARDS = (frozenset(BUFF_MARKERS) | frozenset(OBJECT_MARKERS.values()) |
                frozenset(TRANSFORM_MARKERS) | {MINI_PEKKA})


@lru_cache(maxsize=1)
def _ability_costs():
    path = Path(__file__).resolve().parents[1] / 'data/competitive-16.635/card_logic.json.gz'
    with gzip.open(path, 'rt', encoding='utf-8') as stream:
        nodes = json.load(stream)['nodes']
    return {card: nodes[f'ABILITY.{HEROES[card].ability_id}']['effective_record']['ManaCost']
            for card in MARKER_CARDS}


def is_ability_object(name, data_type, card_id):
    return type(card_id) is int and card_id > 0 and OBJECT_MARKERS.get((name, data_type)) == card_id


@dataclass
class _PublicSource:
    spec: HeroSpec
    name: str
    last_seen: int
    buff_active: bool | None = None
    spends: int = 0
    last_spend: int = -1
    max_hp: int = 0


@dataclass(frozen=True)
class _ChefSample:
    tick: int
    uid: int
    progress: int
    needed: int
    target: int


class _ChefGrants:
    # At 20 ticks/s, retain three seconds of context before an observed level-up.
    LOOKBACK_TICKS = 60
    MAX_SAMPLE_GAP = 7

    def __init__(self):
        self.previous = None
        self.unknown_tick = None
        self.recent = deque()

    def observe(self, frame, enemy):
        tick = frame.tick
        while self.recent and tick-self.recent[0][0] > self.LOOKBACK_TICKS:
            self.recent.popleft()
        if not any(u.team == enemy and u.name == 'ChefTower' and u.hp > 0 for u in frame.units):
            self.previous = None
            return
        kings = {u.uid for u in frame.units if u.team == enemy and u.name == 'ChefTowerKing' and u.hp > 0}
        runtime = frame.meta.get('tower_runtime') or {}
        rows = [s for s in runtime.get('states') or () if isinstance(s, dict) and s.get('uid') in kings and
                s.get('owner') == enemy and s.get('kind') == 'chef']
        if runtime.get('sample_tick') != tick or len(rows) != 1:
            self.unknown_tick = tick
            return
        row = rows[0]
        progress, needed = row.get('cooking_contribution'), row.get('contribution_needed')
        target = row.get('target_uid')
        if (type(progress) is not int or type(needed) is not int or progress < 0 or needed <= 0 or
                type(target) is not int or target < 0):
            self.unknown_tick = tick
            return
        current = _ChefSample(tick, row['uid'], progress, needed, target)
        previous = self.previous
        if previous is None or previous.uid != current.uid or previous.needed != current.needed:
            if tick > self.MAX_SAMPLE_GAP:
                self.unknown_tick = tick
        else:
            if tick-previous.tick > self.MAX_SAMPLE_GAP:
                self.unknown_tick = tick
            if current.progress < previous.progress and current.progress < current.needed:
                # Overflow survives a throw, so the reset can leave a small remainder.
                self.recent.append((tick, previous.target))
        self.previous = current

    def could_explain(self, uid, tick):
        if self.unknown_tick is not None and tick-self.unknown_tick <= self.LOOKBACK_TICKS:
            return True
        return any(target in (0, uid) for _, target in self.recent)


class EnemyAbilityCosts:
    # A projectile or summon can become visible immediately after its carrier dies.
    SOURCE_GRACE_TICKS = 12

    def __init__(self, buff_gid_to_name):
        self.buff_ids = {card: gid for gid, name in buff_gid_to_name.items()
                         for card, marker in BUFF_MARKERS.items() if marker == name}
        self.costs = _ability_costs()
        self.reset()

    def reset(self):
        self.sources = {}
        self.seen_objects = set()
        self.last_tick = -1
        self.chef = _ChefGrants()

    def observe(self, frame, enemy):
        tick = frame.tick
        if tick <= self.last_tick:
            return []
        initial = self.last_tick < 0
        self.last_tick = tick
        self.chef.observe(frame, enemy)
        new_casts = set()
        markers = []
        for unit in frame.units:
            if unit.team != enemy:
                continue
            card = unit.extra.get('card_id', -1)
            data_type = unit.extra.get('data_type')
            data_id = unit.extra.get('data_id')
            if is_ability_object(unit.name, data_type, card):
                markers.append((unit.uid, card))
            if unit.hp <= 0 or card not in MARKER_CARDS:
                continue
            source = self.sources.get(unit.uid)
            if source is not None and source.spec.card_id != card:
                continue
            if (source is not None and source.name == source.spec.source and
                    unit.name == TRANSFORM_MARKERS.get(card) and data_type == 34 and
                    data_id == source.spec.characters[unit.name] and
                    tick-source.last_seen <= self.SOURCE_GRACE_TICKS):
                new_casts.add(unit.uid)
            spec = source_spec(card, unit.name, data_id, data_type)
            if spec is None:
                continue
            if source is None:
                source = self.sources[unit.uid] = _PublicSource(spec, unit.name, tick)
            source.name, source.last_seen = unit.name, tick
            if card == MINI_PEKKA and unit.max_hp > source.max_hp:
                if source.max_hp > 0 and not self.chef.could_explain(unit.uid, tick):
                    new_casts.add(unit.uid)
                source.max_hp = unit.max_hp
            buffs = unit.extra.get('buffs')
            mark = self.buff_ids.get(card)
            if mark is not None and isinstance(buffs, list) and all(isinstance(row,dict) for row in buffs):
                active = any(row.get('buff_id') == mark for row in buffs)
                if active and source.buff_active is not True:
                    new_casts.add(unit.uid)
                source.buff_active = active

        for obj in frame.meta.get('public_objects') or ():
            if obj['owner'] == enemy and is_ability_object(obj['name'], obj['data_type'], obj['card_id']):
                markers.append((obj['uid'], obj['card_id']))
        for uid, card in markers:
            key = (uid, card)
            if key in self.seen_objects:
                continue
            self.seen_objects.add(key)
            candidates = [source_uid for source_uid, source in self.sources.items()
                          if source.spec.card_id == card and tick-source.last_seen <= self.SOURCE_GRACE_TICKS]
            if len(candidates) == 1:
                new_casts.add(candidates[0])

        costs = []
        for uid in sorted(new_casts):
            source = self.sources[uid]
            if source.spends >= source.spec.max_charges:
                continue
            # Boss Bandit's two public buff starts must be separated by its cooldown.
            if source.spec.card_id == 26000103 and source.spends and tick-source.last_spend < 60:
                continue
            source.spends += 1
            source.last_spend = tick
            if not initial:
                costs.append(self.costs[source.spec.card_id])
        return costs
