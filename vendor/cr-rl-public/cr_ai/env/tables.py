"""Offline static tables for cr-rl-public backed by bundled 16.635.1 game data."""
from __future__ import annotations

from collections import defaultdict
import gzip
import json
import os
from pathlib import Path

from ..config import ROOT

ASSETS = os.path.join(ROOT, 'cr_ai', 'assets')
_DEFAULT_DATA_ROOT = Path(ROOT).parents[1] / 'data' / 'competitive-16.635'
LOGIC = str(_DEFAULT_DATA_ROOT)

PAD, UNK = 0, 1
TOWER_NAMES = ('KingTower', 'PrincessTower', 'Cannoneer', 'DaggerDuchess', 'ChefTower')
FORMS = {None: 0, '': 0, 'evo': 1, 'hero': 2}

_NS_TYPE = {
    'CHARACTER': 'character',
    'BUILDING': 'building',
    'PROJECTILE': 'projectile',
    'AEO': 'area_effect',
}

_VOC: dict[str, dict[str, int]] = {}
_CARD_INFO: dict[str, dict] | None = None
_CARD_ID_TO_NAME: dict[int, str] | None = None
_CARD_NAME_TO_ID: dict[str, int] | None = None
_EVO_CYC: dict[str, int] | None = None
_UNITS: dict[str, dict] | None = None
_SPELL_OBJ: dict[str, str] | None = None
_FX_VIS: set[str] | None = None
_BUFFS: dict[str, dict] | None = None
_BUFF_GID_TO_NAME: dict[int, str] | None = None
_SUMMON: dict[str, str] | None = None
_ENTITY_CARD_FORM: dict[str, tuple[str, str, bool]] | None = None

# Exact 16.635.1 runtime form card IDs for all 18 Hero Forms (non-uniform offsets
# verified against normal_form_evidence + 16.635.1 card_logic, e.g. BarbLog=203000107,
# Berserker=203000076, Tombstone=203000088).
HERO_FORM_CARD_IDS: dict[int, tuple[str, str]] = {
    203000000: ('Knight', 'hero'),
    203000002: ('Goblins', 'hero'),
    203000003: ('Giant', 'hero'),
    203000006: ('Balloon', 'hero'),
    203000011: ('Valkyrie', 'hero'),
    203000014: ('Musketeer', 'hero'),
    203000017: ('Wizard', 'hero'),
    203000018: ('MiniPekka', 'hero'),
    203000023: ('IceWizard', 'hero'),
    203000027: ('DarkPrince', 'hero'),
    203000034: ('Bowler', 'hero'),
    203000038: ('IceGolemite', 'hero'),
    203000039: ('MegaMinion', 'hero'),
    203000042: ('ElectroWizard', 'hero'),
    203000062: ('EliteArcher', 'hero'),
    203000076: ('Berserker', 'hero'),
    203000088: ('Tombstone', 'hero'),
    203000107: ('BarbLog', 'hero'),
}

# Primary on-board deployment entities for all 18 Hero Forms (secondary ability/death/
# passive derivatives such as IceWizardHero_IceCube, ElectroWizardHeroZap, MusketeerTurret,
# GoblinHero_Flag_Building, TombstoneHero_Monster_Passive stay primary=False).
_HERO_PRIMARY_OBJECTS: frozenset[str] = frozenset({
    'KnightHero',
    'GoblinHero',
    'GiantHero',
    'BalloonHero',
    'ValkyrieHero',
    'MusketeerHero',
    'WizardHero',
    'MiniPekkaHero',
    'IceWizardHero',
    'ElectroWizardHero',
    'DarkPrinceHero',
    'BowlerHero',
    'IceGolemiteHero',
    'MegaMinionHero',
    'EliteArcherHero',
    'BerserkerHero',
    'TombstoneHero',
    'BarbLogHeroProjectile',
    'BarbLogBarbarianHero',
})

# Non-deployable secondary summons/buildings that must never trigger a fresh card play.
_SECONDARY_NON_PRIMARY: frozenset[str] = frozenset({
    'MightyMinerBomb',
    'ChampionGuard',
    'SkeletonKingSkeleton',
    'BalloonHeroBombExplosion',
    'Ghost_EV1_Summon_Base',
})

# Explicit closure edge cases not linked inside a single card's closure_node_ids.
_EXTRA_ENTITY_CARD_FORM: dict[str, tuple[str, str, bool]] = {
    'BalloonHeroBombExplosion': ('Balloon', 'hero', False),
    'Ghost_EV1_Summon_Base': ('Ghost', 'evo', False),
}


def _data_root() -> Path:
    env = os.environ.get('CR_RL_DATA_ROOT')
    if env:
        return Path(env)
    return _DEFAULT_DATA_ROOT


def _read_gz_json(filename: str) -> dict:
    return json.loads(gzip.decompress((_data_root() / filename).read_bytes()))


def _load_vocab(name: str) -> dict[str, int]:
    if name not in _VOC:
        path = os.path.join(ASSETS, name + '.json')
        with open(path, encoding='utf-8') as f:
            _VOC[name] = json.load(f)
    return _VOC[name]


def unit_vocab() -> dict[str, int]:
    return _load_vocab('unit_vocab')


def card_vocab() -> dict[str, int]:
    return _load_vocab('card_vocab')


def n_units() -> int:
    return max(unit_vocab().values()) + 1


def n_cards() -> int:
    return max(card_vocab().values()) + 1


def unit_id(name: str) -> int:
    if not name:
        return PAD
    return unit_vocab().get(name, UNK)


def card_id(name: str | None) -> int:
    if not name:
        return PAD
    return card_vocab().get(name, UNK)


def _ensure_card_tables() -> None:
    global _CARD_INFO, _CARD_ID_TO_NAME, _CARD_NAME_TO_ID
    if _CARD_INFO is not None:
        return
    raw = _read_gz_json('card_specs.json.gz')
    info: dict[str, dict] = {}
    id_to_name: dict[int, str] = {}
    name_to_id: dict[str, int] = {}
    for spec in raw.get('specs', []):
        nm = spec.get('name')
        cid = spec.get('card_id')
        if not nm:
            continue
        cost = spec.get('elixir_cost')
        if cost is None:
            cost = (spec.get('attributes') or {}).get('ManaCost', 0)
        kind = spec.get('kind') or 'troop'
        info[nm] = {'cost': int(cost or 0), 'kind': str(kind)}
        if cid is not None:
            id_to_name[int(cid)] = nm
            name_to_id[nm] = int(cid)
    _CARD_INFO = info
    _CARD_ID_TO_NAME = id_to_name
    _CARD_NAME_TO_ID = name_to_id


def card_info() -> dict[str, dict]:
    _ensure_card_tables()
    return _CARD_INFO  # type: ignore[return-value]


def card_id_to_name() -> dict[int, str]:
    _ensure_card_tables()
    return _CARD_ID_TO_NAME  # type: ignore[return-value]


def card_name_to_id() -> dict[str, int]:
    _ensure_card_tables()
    return _CARD_NAME_TO_ID  # type: ignore[return-value]


def card_cost(name: str) -> int:
    return int(card_info().get(name, {}).get('cost', 0))


def _ensure_logic_tables() -> None:
    global _UNITS, _SPELL_OBJ, _FX_VIS, _EVO_CYC, _SUMMON
    if _UNITS is not None:
        return
    raw = _read_gz_json('card_logic.json.gz')
    nodes = raw.get('nodes') or {}
    units: dict[str, dict] = {}
    spell_obj: dict[str, str] = {}
    evo_cyc: dict[str, int] = {}
    summon: dict[str, str] = {}

    for _nid, node in nodes.items():
        if not isinstance(node, dict):
            continue
        ns = node.get('namespace')
        name = node.get('name')
        if not name:
            continue
        rec = node.get('effective_record') or node.get('merged_record') or {}
        if not isinstance(rec, dict):
            continue

        if ns == 'SPELL_EVOLVED':
            if name.endswith('_EV1'):
                dec = rec.get('DarkElixirCost')
                if isinstance(dec, int) and dec > 0:
                    evo_cyc[name[:-4]] = dec
            for col in ('Projectile', 'AreaEffectObject', 'CustomFirstProjectile'):
                val = rec.get(col)
                if isinstance(val, str) and val:
                    base_spell = name[:-4] if name.endswith('_EV1') else name
                    spell_obj.setdefault(val, base_spell)
        elif ns in ('SPELL_OTHER', 'SPELL_CHARACTER', 'SPELL_BUILDING', 'SPELL_HERO'):
            if ns in ('SPELL_OTHER', 'SPELL_HERO'):
                base_name = name[:-5] if (ns == 'SPELL_HERO' and name.endswith('_hero')) else name
                for col in ('Projectile', 'AreaEffectObject', 'CustomFirstProjectile'):
                    val = rec.get(col)
                    if isinstance(val, str) and val:
                        spell_obj.setdefault(val, base_name)
            if ns in ('SPELL_CHARACTER', 'SPELL_BUILDING', 'SPELL_OTHER'):
                sc = rec.get('SummonCharacter')
                summon[name] = sc if isinstance(sc, str) and sc else name

        # Resolve unit/building/projectile/AEO type (including EXT inheritance)
        obj_type = _NS_TYPE.get(ns)
        if obj_type is None and ns == 'EXT':
            root_id = str(node.get('inheritance_root_node_id') or '')
            root_ns = root_id.split('.', 1)[0] if '.' in root_id else ''
            obj_type = _NS_TYPE.get(root_ns)
        if obj_type is not None:
            fh = rec.get('FlyingHeight', 0)
            rad = rec.get('Radius', 0)
            dep = rec.get('DeployTime', 0)
            life = rec.get('LifeTime', rec.get('LifeDuration', 0))
            hp = rec.get('Hitpoints', 0)
            entry = {
                'type': obj_type,
                'air': bool(isinstance(fh, (int, float)) and fh > 0),
                'building': (obj_type == 'building') or bool(rec.get('IsBuilding')),
                'radius': float(rad) if isinstance(rad, (int, float)) else 0.0,
                'deploy_ms': int(dep) if isinstance(dep, (int, float)) else 0,
                'lifetime_ms': int(life) if isinstance(life, (int, float)) else 0,
                'hp': int(hp) if isinstance(hp, (int, float)) else 0,
                'target_buildings': bool(rec.get('TargetOnlyBuildings') is True),
            }
            units[name] = entry

    for tname in TOWER_NAMES:
        units.setdefault(tname, {
            'type': 'building', 'air': False, 'building': True,
            'radius': 0.0, 'deploy_ms': 0, 'lifetime_ms': 0, 'hp': 0,
            'target_buildings': False,
        })
        units[tname]['tower'] = True

    fx_vis = {n for n, d in units.items() if d['type'] == 'area_effect'}
    for _nid, node in nodes.items():
        if not isinstance(node, dict):
            continue
        if node.get('namespace') in ('SPELL_OTHER', 'SPELL_EVOLVED'):
            rec = node.get('effective_record') or node.get('merged_record') or {}
            sc = rec.get('SummonCharacter') if isinstance(rec, dict) else None
            if isinstance(sc, str) and sc and units.get(sc, {}).get('type') == 'building' and not units[sc].get('hp'):
                fx_vis.add(sc)

    _UNITS = units
    _SPELL_OBJ = spell_obj
    _FX_VIS = fx_vis
    _EVO_CYC = evo_cyc
    _SUMMON = summon


def unit_table() -> dict[str, dict]:
    _ensure_logic_tables()
    return _UNITS  # type: ignore[return-value]


def spell_objects() -> dict[str, str]:
    _ensure_logic_tables()
    return _SPELL_OBJ  # type: ignore[return-value]


def visible_effects() -> set[str]:
    _ensure_logic_tables()
    return _FX_VIS  # type: ignore[return-value]


def evo_cycles(card: str) -> int | None:
    _ensure_logic_tables()
    return _EVO_CYC.get(card)  # type: ignore[union-attr]


def card_summon() -> dict[str, str]:
    _ensure_logic_tables()
    return _SUMMON  # type: ignore[return-value]


def _ensure_buff_tables() -> None:
    global _BUFFS, _BUFF_GID_TO_NAME
    if _BUFFS is not None:
        return
    raw = _read_gz_json('effects.json.gz')
    buffs: dict[str, dict] = {}
    gid_to_name: dict[int, str] = {}
    for entry in raw.get('effects', []):
        nm = entry.get('effect_name')
        rec = entry.get('resolved_record') or entry.get('raw_record') or {}
        if nm and isinstance(rec, dict):
            buffs[nm] = rec
            gid = entry.get('buff_global_id')
            if isinstance(gid, int) and gid > 0:
                gid_to_name[gid] = nm
    _BUFFS = buffs
    _BUFF_GID_TO_NAME = gid_to_name


def buff_table() -> dict[str, dict]:
    _ensure_buff_tables()
    return _BUFFS  # type: ignore[return-value]


def buff_gid_to_name() -> dict[int, str]:
    _ensure_buff_tables()
    return _BUFF_GID_TO_NAME  # type: ignore[return-value]


def ability_card(unit_name: str, deck) -> str | None:
    best = None
    for c in deck:
        if unit_name == c or unit_name.startswith(c):
            if best is None or len(c) > len(best):
                best = c
    return best


def targets_buildings(card: str) -> bool:
    u = unit_table().get(card_summon().get(card, card), {})
    return bool(u.get('target_buildings'))


def _infer_static_form(obj_name: str) -> str:
    low = obj_name.lower()
    if '_ev1' in low or '_evo' in low or 'ev1_' in low:
        return 'evo'
    if 'hero' in low or obj_name in ('MusketeerTurret', 'SkeletonTrooper'):
        return 'hero'
    return ''


def _ensure_entity_card_form_table() -> None:
    global _ENTITY_CARD_FORM
    if _ENTITY_CARD_FORM is not None:
        return
    cl = _read_gz_json('card_logic.json.gz')
    cs = _read_gz_json('card_specs.json.gz')
    cv = card_vocab()
    nodes = cl.get('nodes') or {}

    # Collect primary deploy object names for evolved and base spells from card_specs / nodes.
    evo_primary: set[str] = set()
    base_primary: set[str] = set()
    for spec in cs.get('specs', []):
        cname = spec.get('name')
        if cname not in cv:
            continue
        attrs = spec.get('attributes') or {}
        for col in ('SummonCharacter', 'Projectile', 'AreaEffectObject', 'CustomFirstProjectile'):
            val = attrs.get(col)
            if isinstance(val, str) and val:
                base_primary.add(val)
        for sf in spec.get('summoned_forms') or ():
            if isinstance(sf, str) and sf:
                base_primary.add(sf)
        ev_def = attrs.get('resolved_evolution_form')
        if isinstance(ev_def, dict):
            for col in ('SummonCharacter', 'Projectile', 'AreaEffectObject', 'CustomFirstProjectile'):
                val = ev_def.get(col)
                if isinstance(val, str) and val:
                    evo_primary.add(val)
        ev_unit = attrs.get('resolved_evolution_unit')
        if isinstance(ev_unit, dict):
            ev_name = (spec.get('evolution') or {}).get('evolution_form_id')
            if isinstance(ev_name, str) and ev_name:
                evo_primary.add(ev_name)
    # Include SPELL_EVOLVED summon/projectile/AEO rows (e.g. AngryBarbarian_EV1, ElectroGiant_EV1).
    for node in nodes.values():
        if not isinstance(node, dict) or node.get('namespace') != 'SPELL_EVOLVED':
            continue
        rec = node.get('effective_record') or node.get('merged_record') or {}
        if not isinstance(rec, dict):
            continue
        for col in ('SummonCharacter', 'Projectile', 'AreaEffectObject', 'CustomFirstProjectile'):
            val = rec.get(col)
            if isinstance(val, str) and val:
                evo_primary.add(val)
    # Also include AngryBarbarian_EV1 (singular character for AngryBarbarians_EV1) & BattleRam_EV1 etc.
    evo_primary.add('AngryBarbarian_EV1')

    obj_to_cards: dict[str, set[str]] = defaultdict(set)
    obj_root_ns: dict[str, str] = {}
    for card_entry in cl.get('cards') or ():
        cname = card_entry.get('name')
        if cname not in cv:
            continue
        for nid in card_entry.get('closure_node_ids') or ():
            node = nodes.get(nid)
            if not isinstance(node, dict):
                continue
            ns = node.get('namespace')
            root = str(node.get('inheritance_root_node_id') or '')
            root_ns = root.split('.', 1)[0] if '.' in root else ns
            if root_ns in ('CHARACTER', 'BUILDING', 'PROJECTILE', 'AEO'):
                oname = node.get('name')
                if isinstance(oname, str) and oname:
                    obj_to_cards[oname].add(cname)
                    obj_root_ns[oname] = root_ns

    table: dict[str, tuple[str, str, bool]] = {}
    for oname, cset in obj_to_cards.items():
        if len(cset) != 1:
            continue
        cname = next(iter(cset))
        form = _infer_static_form(oname)
        if oname in _SECONDARY_NON_PRIMARY:
            primary = False
        elif form == 'hero':
            primary = oname in _HERO_PRIMARY_OBJECTS
        elif form == 'evo':
            primary = oname in evo_primary
        else:
            primary = (oname == cname) or (oname in base_primary and obj_root_ns.get(oname) != 'PROJECTILE') or (
                oname in spell_objects()
            )
        table[oname] = (cname, form, primary)

    for oname, entry in _EXTRA_ENTITY_CARD_FORM.items():
        table.setdefault(oname, entry)

    _ENTITY_CARD_FORM = table


def entity_card_form_table() -> dict[str, tuple[str, str, bool]]:
    """Static 16.635.1 map: object_name -> (base_card_name, form, is_primary_deploy)."""
    _ensure_entity_card_form_table()
    return _ENTITY_CARD_FORM  # type: ignore[return-value]


def form_card_id_table() -> dict[int, tuple[str, str]]:
    """Static 16.635.1 map: high-bit hero form card_id -> (base_card_name, form)."""
    return HERO_FORM_CARD_IDS


def resolve_entity_card_form(obj_name: str, raw_card_id: int = -1) -> tuple[str, str, bool]:
    """Resolve an on-board object to (base_card_name, form, is_primary_deploy).

    Returns ('', '', False) when the object cannot be attributed unambiguously.
    """
    cv = card_vocab()
    entry = entity_card_form_table().get(obj_name)
    if entry is not None:
        return entry
    inferred_form = _infer_static_form(obj_name)
    if raw_card_id in HERO_FORM_CARD_IDS:
        cname, form = HERO_FORM_CARD_IDS[raw_card_id]
        primary = obj_name in _HERO_PRIMARY_OBJECTS
        return cname, form, primary
    if raw_card_id > 0:
        cname = card_id_to_name().get(int(raw_card_id), '')
        if cname in cv:
            if obj_name in _SECONDARY_NON_PRIMARY:
                return cname, inferred_form, False
            # Shared multi-card entities (e.g. Barbarian_EV1 from Barbarians vs BattleRam,
            # or Skeleton from Skeletons vs SkeletonArmy vs Graveyard) disambiguated by card_id.
            primary = (inferred_form != 'hero') or (obj_name in _HERO_PRIMARY_OBJECTS)
            return cname, inferred_form, primary
    sp_card = spell_objects().get(obj_name, '')
    if sp_card in cv:
        return sp_card, inferred_form, (obj_name not in _SECONDARY_NON_PRIMARY)
    return '', inferred_form, False
