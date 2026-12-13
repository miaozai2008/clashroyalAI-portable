"""Pinned identities for target-free champions; research is not live approval."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

REGISTRY_PATH = Path(__file__).resolve().parents[1] / 'profiles/heroes-16.635.1.json'
def identity_digest(data):
    # Runtime validation evidence can grow without changing the native ABI.
    identities = [{k: v for k, v in row.items() if k != 'validated'} for row in data['cards']]
    return hashlib.sha256(json.dumps(identities,sort_keys=True,ensure_ascii=True,
                                    separators=(',', ':')).encode()).hexdigest()


@dataclass(frozen=True)
class HeroSpec:
    card_id: int
    name: str
    label: str
    ability_id: str
    source: str
    characters: Mapping[str, int]
    max_charges: int
    validated: bool
    base_card_id: int | None = None
    form_spell: str | None = None
    source_variants: tuple[str, ...] = ()
    deployments: tuple[tuple[str, int], ...] = ()
    transformed_successor: str | None = None
    require_membership: bool = False

    @property
    def source_gid(self):
        return self.characters[self.source]

    def matches_deployment(self, name, data_id, data_type):
        if not self.deployments:
            return name==self.source and data_id==self.source_gid and data_type==34
        return (name,data_type) in self.deployments and self.characters[name]==data_id


_data = json.loads(REGISTRY_PATH.read_text(encoding='utf-8'))
REGISTRY_SHA256 = identity_digest(_data)
if _data['schema'] != 'firstlight-hero-registry/1' or _data['release'] != '16.635.1':
    raise ValueError('Unsupported hero registry')
HEROES = MappingProxyType({row['card_id']: HeroSpec(**{**row,
    'characters': MappingProxyType(row['characters']),
    'source_variants': tuple(row.get('source_variants', ())),
    'deployments': tuple(map(tuple,row.get('deployments', ())))}) for row in _data['cards']})
VALIDATED_CARDS = frozenset(cid for cid, spec in HEROES.items() if spec.validated)


def configured_hero_cards(extension):
    approved = extension.get('supported_cards', [])
    experimental = extension.get('field_test_cards', [])
    if (not isinstance(approved,list) or not isinstance(experimental,list) or
            any(type(cid) is not int for cid in approved+experimental) or
            len(set(approved+experimental)) != len(approved+experimental) or
            not set(approved)<=VALIDATED_CARDS or
            bool(set(experimental) & VALIDATED_CARDS) or
            any(cid not in HEROES for cid in experimental)):
        raise ValueError('Incomplete or unsupported hero capability profile')
    return frozenset(approved+experimental)


def registry_digest_for_cards(cards):
    return identity_digest({'cards': [row for row in _data['cards'] if row['card_id'] in cards]})
# All 8 Champions (direct heroes) in Null's Royale 16.635.1:
# MightyMiner, SkeletonKing, ArcherQueen, GoldenKnight, Monk, LittlePrince, Goblinstein, BossBandit.
DIRECT_HERO_CARD_IDS = frozenset({
    26000065, 26000069, 26000072, 26000074, 26000077, 26000093, 26000099, 26000103,
})


def hero_by_name(name):
    return next((s for s in HEROES.values() if name in (s.name, s.label)), None)


def source_spec(card_id, name, data_id, data_type=34):
    if type(card_id) is not int or type(data_id) is not int or type(data_type) is not int:
        return None
    spec = HEROES.get(card_id)
    return spec if (spec and data_type == 34 and name in (spec.source,*spec.source_variants) and
                    spec.characters[name] == data_id) else None
