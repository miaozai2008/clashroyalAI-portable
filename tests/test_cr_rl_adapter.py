"""Offline unit and end-to-end tests for cr-rl-public adapter and extended reader."""
from pathlib import Path
import sys

import numpy as np
import pytest
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
from portable_config import bootstrap, load_config
bootstrap()

from cr_rl_adapter import (
    CrRlLoaded,
    CrRlPolicy,
    is_cr_rl_checkpoint,
    load_policy_checkpoint,
)
from contracts import UnsupportedFrame
from execution import Executor
from hero_registry import VALIDATED_CARDS
from native_frames import NativeFrameDecoder, PUBLIC_RUNTIME_SCHEMA, redact_frame
from observe_online import Observer
from royaleviser.model import Frame, Names, Player, Unit
from tower_telemetry import TERMINAL_SCHEMA


PPO_CKPT = ROOT / 'models' / 'ppo_step724051358.pt'


@pytest.fixture(scope='module')
def loaded_crrl():
    torch.set_num_threads(1)
    loaded = load_policy_checkpoint(PPO_CKPT, device='cpu')
    assert isinstance(loaded, CrRlLoaded)
    return loaded


def _tower_units(hp0=(4824, 3052, 3052), hp1=(4824, 3052, 3052)):
    return [
        Unit(5000000, 0, 2, 'KingTower', 9000, 3000, hp0[0], 4824, 0, False, 0, 0, None, [], None, None,
             {'card_id': -1, 'data_id': 35000000, 'data_type': 35}),
        Unit(5000001, 0, 3, 'PrincessTower', 3500, 6500, hp0[1], 3052, 0, False, 0, 0, None, [], None, None,
             {'card_id': -1, 'data_id': 35000001, 'data_type': 35}),
        Unit(5000002, 0, 3, 'PrincessTower', 14500, 6500, hp0[2], 3052, 0, False, 0, 0, None, [], None, None,
             {'card_id': -1, 'data_id': 35000001, 'data_type': 35}),
        Unit(5000003, 1, 2, 'KingTower', 9000, 29000, hp1[0], 4824, 0, False, 0, 0, None, [], None, None,
             {'card_id': -1, 'data_id': 35000000, 'data_type': 35}),
        Unit(5000004, 1, 3, 'PrincessTower', 14500, 25500, hp1[1], 3052, 0, False, 0, 0, None, [], None, None,
             {'card_id': -1, 'data_id': 35000001, 'data_type': 35}),
        Unit(5000005, 1, 3, 'PrincessTower', 3500, 25500, hp1[2], 3052, 0, False, 0, 0, None, [], None, None,
             {'card_id': -1, 'data_id': 35000001, 'data_type': 35}),
    ]


def _make_frame(actor=0, tick=120, elixir_milli=8000, deck=None, units=None, public_objects=None, hero_runtime=None):
    deck = deck or ['Graveyard', 'BabyDragon', 'Knight', 'Tombstone', 'IceWizard', 'Poison', 'Tornado', 'BarbLog']
    players = []
    for owner in (0, 1):
        own = owner == actor
        players.append(Player(
            team=owner,
            elixir_milli=elixir_milli if own else 0,
            elixir_known=own,
            hand=deck[:4] if own else ['?'] * 4,
            hand_known=own,
            next_card=deck[4] if own else None,
            cycle=deck[5:] if own else [],
            deck=deck if own else [],
            deck_known=own,
            crowns=0,
            tower_hp=[4824, 3052, 3052],
            tower_max_hp=[4824, 3052, 3052],
            king_active=None,
        ))
    all_units = _tower_units() + list(units or [])
    meta = {
        'source': 'firstlight-native',
        'local_team': actor,
        'mode': 72000006,
        'native_battle': 'abc123',
        'public_runtime_schema': PUBLIC_RUNTIME_SCHEMA,
    }
    if public_objects is not None:
        meta['public_objects'] = public_objects
    if hero_runtime is not None:
        meta['hero_runtime'] = hero_runtime
    return Frame(
        tick=tick, tick_ms=50, units_per_tile=1000,
        players=players, units=all_units, spells=[],
        overtime=tick >= 3600, game_over=False, winner=-1, crowns=[0, 0], meta=meta,
    )


def test_checkpoint_detection_and_offline_tables(loaded_crrl, tmp_path):
    from cr_ai.env import tables as T_cr

    dummy_ckpt = tmp_path / 'other.pt'
    torch.save({'format': 'other'}, dummy_ckpt)
    assert is_cr_rl_checkpoint(PPO_CKPT) is True
    assert is_cr_rl_checkpoint(dummy_ckpt) is False
    assert sum(p.numel() for p in loaded_crrl.model.parameters()) == 35_376_381
    assert loaded_crrl.step == 724_051_358

    for cname in T_cr.card_vocab():
        assert T_cr.card_cost(cname) >= 0

    ut = T_cr.unit_table()
    for name in ('IceWizardHero', 'IceWizardHero_IceCube', 'IceWizardHero_FreezeAeo',
                 'ElectroWizardHero', 'ElectroWizardHeroZap', 'FireballSpell', 'Poison'):
        assert T_cr.unit_id(name) != T_cr.UNK
        assert name in ut
    assert ut['FireballSpell']['radius'] == 2500.0
    assert ut['IceWizardHero_FreezeAeo']['radius'] == 2500.0
    assert ut['ElectroWizardHeroZap']['radius'] == 3000.0
    assert T_cr.buff_gid_to_name()[9000002] == 'Poison'
    assert T_cr.buff_gid_to_name()[9000003] == 'IceWizardSlowDown'


def test_native_frame_decoder_parses_and_redacts_public_objects():
    decoder = NativeFrameDecoder()
    deck_ids = [28000010, 26000015, 26000000, 27000009, 26000023, 28000009, 28000012, 28000015]
    towers = [
        {'uid': 5000000, 'data_id': 35000000, 'data_type': 35, 'card_id': -1, 'owner': 0, 'kind': 2,
         'name': 'KingTower', 'x': 9000, 'y': 3000, 'hp': 4824, 'max_hp': 4824, 'shield': None},
        {'uid': 5000001, 'data_id': 35000001, 'data_type': 35, 'card_id': -1, 'owner': 0, 'kind': 3,
         'name': 'PrincessTower', 'x': 3500, 'y': 6500, 'hp': 3052, 'max_hp': 3052, 'shield': None},
        {'uid': 5000002, 'data_id': 35000001, 'data_type': 35, 'card_id': -1, 'owner': 0, 'kind': 3,
         'name': 'PrincessTower', 'x': 14500, 'y': 6500, 'hp': 3052, 'max_hp': 3052, 'shield': None},
        {'uid': 5000003, 'data_id': 35000000, 'data_type': 35, 'card_id': -1, 'owner': 1, 'kind': 2,
         'name': 'KingTower', 'x': 9000, 'y': 29000, 'hp': 4824, 'max_hp': 4824, 'shield': None},
        {'uid': 5000004, 'data_id': 35000001, 'data_type': 35, 'card_id': -1, 'owner': 1, 'kind': 3,
         'name': 'PrincessTower', 'x': 14500, 'y': 25500, 'hp': 3052, 'max_hp': 3052, 'shield': None},
        {'uid': 5000005, 'data_id': 35000001, 'data_type': 35, 'card_id': -1, 'owner': 1, 'kind': 3,
         'name': 'PrincessTower', 'x': 3500, 'y': 25500, 'hp': 3052, 'max_hp': 3052, 'shield': None},
    ]
    row = {
        'active': True,
        'tick': 120,
        'battle': 'b1',
        'full_state': {
            'schema': 'firstlight-state/1',
            'public_runtime_schema': PUBLIC_RUNTIME_SCHEMA,
            'owner': 0,
            'elixir_raw': 80000,
            'mode': 4,  # Native session mode, not a ruleset ID.
            'deck': deck_ids,
            'hand': [0, 1, 2, 3],
            'cycle': [4, 5, 6, 7],
            'units': towers,
            'public_objects': [
                {'uid': 6000010, 'data_id': 10000000, 'data_type': 10, 'card_id': 28000000,
                 'owner': 1, 'name': 'FireballSpell', 'x': 4000, 'y': 10000,
                 'dest_x': 3500, 'dest_y': 6500, 'terminal': 0},
                {'uid': 6000011, 'data_id': 22000001, 'data_type': 22, 'card_id': 28000009,
                 'owner': 1, 'name': 'IceWizardHero_FreezeAeo', 'x': 5000, 'y': 14000},
                # Invalid entries should be ignored without breaking the frame
                {'uid': 6000011, 'data_id': 22000001, 'data_type': 22, 'card_id': -1,
                 'owner': 1, 'name': 'DuplicateUid', 'x': 5000, 'y': 14000},
                {'uid': 6000012, 'data_id': 22000001, 'data_type': 99, 'card_id': -1,
                 'owner': 1, 'name': 'BadType', 'x': 5000, 'y': 14000},
            ],
        },
    }
    frame = decoder.convert(row)
    pos = frame.meta['public_objects']
    assert len(pos) == 2
    assert pos[0]['name'] == 'FireballSpell' and pos[0]['dest_x'] == 3500 and pos[0]['terminal'] == 0
    assert pos[1]['name'] == 'IceWizardHero_FreezeAeo' and pos[1]['data_type'] == 22

    redacted = redact_frame(frame, actor=0)
    assert len(redacted['meta']['public_objects']) == 2
    assert redacted['players'][1]['elixir_known'] is False
    assert redacted['players'][1]['hand'] == []


@pytest.mark.parametrize('actor', [0, 1])
def test_crrl_policy_enemy_hero_ice_and_electro_wizards_and_spells(loaded_crrl, actor):
    from cr_ai.env import rasterize as R_cr, tables as T_cr

    enemy = 1 - actor
    policy = CrRlPolicy(loaded_crrl, actor, sample=False)
    enemy_units = [
        Unit(5000101, enemy, 0, 'IceWizardHero', 5000, 18000, 680, 680, 0, False, 0, 0, None, [], None, None,
             {'card_id': 203000023, 'data_id': 1741956296, 'data_type': 34,
              'buffs': [{'buff_id': 9000002, 'remaining_ms': 1000}]}),
        Unit(5000102, enemy, 0, 'IceWizardHero_IceCube', 5200, 17500, 300, 300, 0, False, 0, 0, None, [], None, None,
             {'card_id': 203000023, 'data_id': 3860652037, 'data_type': 34}),
        Unit(5000103, enemy, 0, 'ElectroWizardHero', 12000, 19000, 713, 713, 0, False, 0, 0, None, [], None, None,
             {'card_id': 203000042, 'data_id': 2014338823, 'data_type': 34,
              'buffs': [{'buff_id': 9000003, 'remaining_ms': 1500}]}),
        # Multi-unit spawn burst: 3 Skeletons on same tick should deduct elixir only ONCE
        Unit(5000110, enemy, 0, 'Skeleton', 8000, 20000, 81, 81, 0, False, 0, 0, None, [], None, None,
             {'card_id': 26000010, 'data_id': 34000010, 'data_type': 34}),
        Unit(5000111, enemy, 0, 'Skeleton', 8300, 20000, 81, 81, 0, False, 0, 0, None, [], None, None,
             {'card_id': 26000010, 'data_id': 34000010, 'data_type': 34}),
        Unit(5000112, enemy, 0, 'Skeleton', 8600, 20000, 81, 81, 0, False, 0, 0, None, [], None, None,
             {'card_id': 26000010, 'data_id': 34000010, 'data_type': 34}),
    ]
    public_objects = [
        {'uid': 6000201, 'data_id': 22000099, 'data_type': 22, 'card_id': -1,
         'owner': enemy, 'name': 'IceWizardHero_FreezeAeo', 'x': 5200, 'y': 17500},
        {'uid': 6000202, 'data_id': 22000098, 'data_type': 22, 'card_id': -1,
         'owner': enemy, 'name': 'ElectroWizardHeroZap', 'x': 12000, 'y': 19000},
        {'uid': 6000203, 'data_id': 10000000, 'data_type': 10, 'card_id': 28000000,
         'owner': enemy, 'name': 'FireballSpell', 'x': 4000, 'y': 11000,
         'dest_x': 3500, 'dest_y': 6500, 'terminal': 0},
        # Finished projectile must be ignored
        {'uid': 6000204, 'data_id': 10000000, 'data_type': 10, 'card_id': 28000000,
         'owner': enemy, 'name': 'FireballSpell', 'x': 3500, 'y': 6500,
         'dest_x': 3500, 'dest_y': 6500, 'terminal': 1},
    ]

    # Pre-deploy warmup tick (< 90) updates LSTM & returns None
    warmup = _make_frame(actor=actor, tick=60, elixir_milli=7000)
    assert policy.step(warmup) is None

    frame1 = _make_frame(actor=actor, tick=120, elixir_milli=8500, units=enemy_units, public_objects=public_objects)
    units_arr, statuses, _, _ = policy._build_units_and_statuses(frame1, {})
    uids_present = set(int(x) for x in units_arr['uid'])
    assert T_cr.unit_id('IceWizardHero') in uids_present
    assert T_cr.unit_id('IceWizardHero_IceCube') in uids_present
    assert T_cr.unit_id('IceWizardHero_FreezeAeo') in uids_present
    assert T_cr.unit_id('ElectroWizardHero') in uids_present
    assert T_cr.unit_id('ElectroWizardHeroZap') in uids_present
    assert T_cr.unit_id('FireballSpell') in uids_present
    assert 6000204 not in set(int(x) for x in units_arr['oid'])
    assert 'Poison' in statuses[5000101]
    assert 'IceWizardSlowDown' in statuses[5000103]

    gi, gf = R_cr.rasterize(units_arr, actor)
    assert (gi[4] != 0).any()
    assert (gf[14] < 0).any()  # enemy spell footprint rendered

    # Fresh policy for clean burst-dedup + decision test
    policy2 = CrRlPolicy(loaded_crrl, actor, sample=False)
    dec1 = policy2.step(frame1)
    assert dec1 is not None
    assert len(dec1.decoded.actions) == 1
    assert -1.0 <= dec1.value <= 1.0
    seen_map = dict(policy2.opp_tracker.seen)
    assert seen_map.get('IceWizard') == 'hero'
    assert seen_map.get('ElectroWizard') == 'hero'
    assert seen_map.get('Fireball') == ''
    assert policy2.opp_tracker.counts.get('Skeletons') == 1  # deduplicated burst!

    # Second step with moved unit verifies velocity computation & Executor compatibility
    moved = [Unit(5000101, enemy, 0, 'IceWizardHero', 5000, 17500, 680, 680, 0, False, 0, 0, None, [], None, None,
                  {'card_id': 203000023, 'data_id': 1741956296, 'data_type': 34})]
    frame2 = _make_frame(actor=actor, tick=125, elixir_milli=9000, units=moved, public_objects=public_objects[:1])
    dec2 = policy2.step(frame2)
    assert dec2 is not None
    executor = Executor(actor, Names.live(), ability_session=1, ability_cards=VALIDATED_CARDS)
    executor.plan(dec2.decoded.actions, frame2, now=10.0)


def test_crrl_policy_deterministic_vs_sampled(loaded_crrl):
    frame = _make_frame(actor=0, tick=140, elixir_milli=9500)
    p1 = CrRlPolicy(loaded_crrl, 0, sample=False)
    p2 = CrRlPolicy(loaded_crrl, 0, sample=False)
    d1 = p1.step(frame)
    d2 = p2.step(frame)
    assert [a.to_dict() for a in d1.decoded.actions] == [a.to_dict() for a in d2.decoded.actions]

    ps = CrRlPolicy(loaded_crrl, 0, sample=True, temperature=0.6)
    ds = ps.step(frame)
    assert ds is not None and len(ds.decoded.actions) == 1


def test_crrl_policy_own_champion_ability_and_safety_bounds(loaded_crrl):
    # Own validated ArcherQueen with ready hero_runtime is accepted
    deck_aq = ['ArcherQueen', 'BabyDragon', 'Knight', 'Tombstone', 'IceWizard', 'Poison', 'Tornado', 'BarbLog']
    aq_unit = Unit(5000300, 0, 0, 'ArcherQueen', 7000, 11000, 1000, 1000, 0, False, 0, 0, None, [], None, None,
                   {'card_id': 26000072, 'data_id': 34000093, 'data_type': 34})
    hero_rt = {
        'schema': 'firstlight-abilities/1',
        'battle': 'abc123',
        'owner': 0,
        'frame_tick': 140,
        'sample_tick': 140,
        'states': [{
            'source_entity': 5000300,
            'source_card_id': 26000072,
            'ability_id': 'ArcherQueenRapid',
            'controller_slot': 0,
            'elixir_cost': 1,
            'charges': 1,
            'remaining_cooldown_ms': 0,
            'phase': 'ready',
            'available': True,
            'native_status': 2,
        }],
    }
    frame = _make_frame(actor=0, tick=140, elixir_milli=8000, deck=deck_aq, units=[aq_unit], hero_runtime=hero_rt)
    policy = CrRlPolicy(loaded_crrl, 0, sample=False, hero_cards=VALIDATED_CARDS)
    ab_rows, ab_map = policy._collect_own_abilities(frame)
    assert len(ab_rows) == 1 and ab_rows[0]['available'] is True and 5000300 in ab_map
    assert policy.step(frame) is not None

    # Own unvalidated Champion (SkeletonKing = 26000069) must fail closed
    deck_sk = ['SkeletonKing', 'BabyDragon', 'Knight', 'Tombstone', 'IceWizard', 'Poison', 'Tornado', 'BarbLog']
    bad_champ = _make_frame(actor=0, tick=140, deck=deck_sk)
    with pytest.raises(UnsupportedFrame, match='Champion'):
        CrRlPolicy(loaded_crrl, 0).step(bad_champ)

    # Own hero form unit on board must fail closed
    own_hero = Unit(5000301, 0, 0, 'IceWizardHero', 7000, 11000, 680, 680, 0, False, 0, 0, None, [], None, None,
                    {'card_id': 203000023, 'data_id': 1741956296, 'data_type': 34})
    with pytest.raises(UnsupportedFrame, match='own special form'):
        CrRlPolicy(loaded_crrl, 0).step(_make_frame(actor=0, tick=140, units=[own_hero]))


def test_standalone_observer_runs_crrl_with_enemy_heroes_and_public_objects(loaded_crrl):
    events = []
    frames_out = []
    obs = Observer(loaded_crrl, lambda k, **v: events.append((k, v)), frames_out.append)
    deck_ids = [28000010, 26000015, 26000000, 27000009, 26000023, 28000009, 28000012, 28000015]
    towers = [
        {'uid': 5000000, 'data_id': 35000000, 'data_type': 35, 'card_id': -1, 'owner': 0, 'kind': 2,
         'name': 'KingTower', 'x': 9000, 'y': 3000, 'hp': 4824, 'max_hp': 4824, 'shield': None},
        {'uid': 5000001, 'data_id': 35000001, 'data_type': 35, 'card_id': -1, 'owner': 0, 'kind': 3,
         'name': 'PrincessTower', 'x': 3500, 'y': 6500, 'hp': 3052, 'max_hp': 3052, 'shield': None},
        {'uid': 5000002, 'data_id': 35000001, 'data_type': 35, 'card_id': -1, 'owner': 0, 'kind': 3,
         'name': 'PrincessTower', 'x': 14500, 'y': 6500, 'hp': 3052, 'max_hp': 3052, 'shield': None},
        {'uid': 5000003, 'data_id': 35000000, 'data_type': 35, 'card_id': -1, 'owner': 1, 'kind': 2,
         'name': 'KingTower', 'x': 9000, 'y': 29000, 'hp': 4824, 'max_hp': 4824, 'shield': None},
        {'uid': 5000004, 'data_id': 35000001, 'data_type': 35, 'card_id': -1, 'owner': 1, 'kind': 3,
         'name': 'PrincessTower', 'x': 14500, 'y': 25500, 'hp': 3052, 'max_hp': 3052, 'shield': None},
        {'uid': 5000005, 'data_id': 35000001, 'data_type': 35, 'card_id': -1, 'owner': 1, 'kind': 3,
         'name': 'PrincessTower', 'x': 3500, 'y': 25500, 'hp': 3052, 'max_hp': 3052, 'shield': None},
        {'uid': 5000201, 'data_id': 1741956296, 'data_type': 34, 'card_id': 203000023, 'owner': 1, 'kind': 0,
         'name': 'IceWizardHero', 'x': 5000, 'y': 19000, 'hp': 680, 'max_hp': 680, 'shield': None},
        {'uid': 5000202, 'data_id': 2014338823, 'data_type': 34, 'card_id': 203000042, 'owner': 1, 'kind': 0,
         'name': 'ElectroWizardHero', 'x': 13000, 'y': 20000, 'hp': 713, 'max_hp': 713, 'shield': None},
    ]
    obs.receive({
        'active': True,
        'generation': 1,
        'tick': 130,
        'battle': 'obs1',
        'states': [],
        'full_state': {
            'schema': 'firstlight-state/1',
            'public_runtime_schema': PUBLIC_RUNTIME_SCHEMA,
            'owner': 0,
            'elixir_raw': 85000,
            'mode': 4,  # Native session mode, not a ruleset ID.
            'deck': deck_ids,
            'hand': [0, 1, 2, 3],
            'cycle': [4, 5, 6, 7],
            'units': towers,
            'public_objects': [
                {'uid': 6000301, 'data_id': 22000099, 'data_type': 22, 'card_id': -1,
                 'owner': 1, 'name': 'IceWizardHero_FreezeAeo', 'x': 5000, 'y': 19000},
            ],
        },
    }, received=100.0)
    obs.receive({
        'kind': 'battle_terminal',
        'schema': TERMINAL_SCHEMA,
        'generation': 1,
        'tick': 135,
        'world_result_raw': 0,
        'winner': 0,
    }, received=100.3)

    kinds = [k for k, _ in events]
    assert 'match_start' in kinds
    assert 'decision' in kinds
    assert 'telemetry_wait' not in kinds
    assert 'match_end' in kinds
    dec_event = next(v for k, v in events if k == 'decision')
    assert 'value' in dec_event and len(dec_event['actions']) == 1
    assert obs.matches[0]['terminal']['winner'] == 0


def test_static_entity_card_form_table_covers_all_16635_heroes_and_evolutions():
    import gzip
    import json
    from cr_ai.env import tables as T_cr

    cl = json.loads(gzip.decompress(
        (ROOT / 'data/competitive-16.635/card_logic.json.gz').read_bytes()
    ))
    nodes = cl['nodes']
    uv = T_cr.unit_vocab()
    cv = T_cr.card_vocab()

    # All 18 Hero Form high-bit card IDs map to exact base cards
    fids = T_cr.form_card_id_table()
    assert len(fids) == 18
    assert fids[203000023] == ('IceWizard', 'hero')
    assert fids[203000042] == ('ElectroWizard', 'hero')
    assert fids[203000107] == ('BarbLog', 'hero')
    assert fids[203000076] == ('Berserker', 'hero')
    assert fids[203000088] == ('Tombstone', 'hero')

    # Every single 16.635.1 Hero & live _EV1 logic object in unit_vocab resolves deterministically
    hero_checked = 0
    evo_checked = 0
    for n in nodes.values():
        if not isinstance(n, dict):
            continue
        ns = n.get('namespace')
        nm = n.get('name', '')
        root = str(n.get('inheritance_root_node_id') or '')
        root_ns = root.split('.', 1)[0] if '.' in root else ns
        if root_ns not in ('CHARACTER', 'BUILDING', 'PROJECTILE', 'AEO') or nm not in uv:
            continue
        if 'hero' in nm.lower():
            cname, form, _ = T_cr.resolve_entity_card_form(nm)
            assert cname in cv and form == 'hero', f'Hero object failed resolution: {nm} -> {(cname, form)}'
            hero_checked += 1
        elif '_ev1' in nm.lower() or '_evo' in nm.lower() or 'ev1_' in nm.lower():
            if nm == 'Barbarian_EV1':
                assert T_cr.resolve_entity_card_form(nm, 26000008) == ('Barbarians', 'evo', True)
                assert T_cr.resolve_entity_card_form(nm, 26000036) == ('BattleRam', 'evo', True)
            else:
                cname, form, _ = T_cr.resolve_entity_card_form(nm)
                assert cname in cv and form == 'evo', f'Evo object failed resolution: {nm} -> {(cname, form)}'
            evo_checked += 1
    assert hero_checked == 64
    assert evo_checked >= 115

    # Verify exact (base_card, form, is_primary) for non-prefix and secondary derivatives
    expected = {
        'IceWizardHero': ('IceWizard', 'hero', True),
        'IceWizardHero_IceCube': ('IceWizard', 'hero', False),
        'IceWizardHero_FreezeAeo': ('IceWizard', 'hero', False),
        'ElectroWizardHero': ('ElectroWizard', 'hero', True),
        'ElectroWizardHeroZap': ('ElectroWizard', 'hero', False),
        'BarbLogHeroProjectile': ('BarbLog', 'hero', True),
        'BarbLogBarbarianHero': ('BarbLog', 'hero', True),
        'BarbLogBarbarianHeroNaked': ('BarbLog', 'hero', False),
        'GoblinHero': ('Goblins', 'hero', True),
        'GoblinHero_Flag_Building': ('Goblins', 'hero', False),
        'GoblinHero_Base': ('Goblins', 'hero', False),
        'MusketeerHero': ('Musketeer', 'hero', True),
        'MusketeerTurret': ('Musketeer', 'hero', False),
        'Musketeer_hero_DummyBuilding': ('Musketeer', 'hero', False),
        'TombstoneHero': ('Tombstone', 'hero', True),
        'TombstoneHero_Monster_Passive': ('Tombstone', 'hero', False),
        'TombstoneHeroSkeleton': ('Tombstone', 'hero', False),
        'BalloonHero': ('Balloon', 'hero', True),
        'BalloonHero_Bomb': ('Balloon', 'hero', False),
        'BalloonHeroBombExplosion': ('Balloon', 'hero', False),
        'SkeletonTrooper': ('Balloon', 'hero', False),
        'AngryBarbarian_EV1': ('AngryBarbarians', 'evo', True),
        'GoblinBarrelSpell_EV1': ('GoblinBarrel', 'evo', True),
        'Zap_EV1': ('Zap', 'evo', True),
        'SnowballSpell_EV1': ('Snowball', 'evo', True),
        'ElectroGiant_EV1': ('ElectroGiant', 'evo', True),
        'ElectroGiant_EV1_Pulse_AEO': ('ElectroGiant', 'evo', False),
        'IceSpirits_EV1': ('IceSpirits', 'evo', True),
        'Ghost_EV1_Summon_Base': ('Ghost', 'evo', False),
    }
    for obj_name, want in expected.items():
        assert T_cr.resolve_entity_card_form(obj_name) == want, obj_name


def test_opponent_tracker_secondary_spawns_and_barblog_dedup(loaded_crrl):
    policy = CrRlPolicy(loaded_crrl, actor=0, sample=False)
    # 1. Tick 120: Enemy deploys IceWizardHero + BarbLogHeroProjectile
    f1 = _make_frame(
        actor=0, tick=120, elixir_milli=8000,
        units=[
            Unit(5001001, 1, 0, 'IceWizardHero', 5000, 19000, 680, 680, 0, False, 0, 0, None, [], None, None,
                 {'card_id': 203000023, 'data_id': 1741956296, 'data_type': 34}),
        ],
        public_objects=[
            {'uid': 6001001, 'data_id': 10000105, 'data_type': 10, 'card_id': 203000107,
             'owner': 1, 'name': 'BarbLogHeroProjectile', 'x': 12000, 'y': 15000, 'terminal': 0},
        ],
    )
    policy.step(f1)
    assert policy.opp_tracker.counts == {'IceWizard': 1, 'BarbLog': 1}
    assert policy.opp_tracker.history == ['IceWizard', 'BarbLog']

    # 2. Tick 150 (+30 ticks): BarbLogBarbarianHero pops out of the same barrel,
    #    and IceWizardHero activates ability (IceCube + FreezeAeo), plus MusketeerTurret
    #    & GoblinHero_Flag_Building appear.
    f2 = _make_frame(
        actor=0, tick=150, elixir_milli=8500,
        units=[
            Unit(5001001, 1, 0, 'IceWizardHero', 5000, 18000, 680, 680, 0, False, 0, 0, None, [], None, None,
                 {'card_id': 203000023, 'data_id': 1741956296, 'data_type': 34}),
            Unit(5001002, 1, 0, 'IceWizardHero_IceCube', 5200, 17800, 300, 300, 0, False, 0, 0, None, [], None, None,
                 {'card_id': 203000023, 'data_id': 3860652037, 'data_type': 34}),
            Unit(5001003, 1, 0, 'BarbLogBarbarianHero', 12000, 13000, 670, 670, 0, False, 0, 0, None, [], None, None,
                 {'card_id': 203000107, 'data_id': 1111111, 'data_type': 34}),
            Unit(5001004, 1, 1, 'MusketeerTurret', 10000, 20000, 500, 500, 0, False, 0, 0, None, [], None, None,
                 {'card_id': -1, 'data_id': 2222222, 'data_type': 35}),
            Unit(5001005, 1, 1, 'GoblinHero_Flag_Building', 7000, 21000, 400, 400, 0, False, 0, 0, None, [], None, None,
                 {'card_id': -1, 'data_id': 3333333, 'data_type': 35}),
        ],
        public_objects=[
            {'uid': 6001002, 'data_id': 22000099, 'data_type': 22, 'card_id': -1,
             'owner': 1, 'name': 'IceWizardHero_FreezeAeo', 'x': 5200, 'y': 17800},
        ],
    )
    policy.step(f2)
    # No duplicate BarbLog or IceWizard plays, and Musketeer/Goblins seen as hero without fake play debit
    assert policy.opp_tracker.counts == {'IceWizard': 1, 'BarbLog': 1}
    assert policy.opp_tracker.history == ['IceWizard', 'BarbLog']
    seen = dict(policy.opp_tracker.seen)
    assert seen['IceWizard'] == 'hero'
    assert seen['BarbLog'] == 'hero'
    assert seen['Musketeer'] == 'hero'
    assert seen['Goblins'] == 'hero'

    # Own MusketeerTurret must still be rejected as own special form
    own_turret = Unit(5001099, 0, 1, 'MusketeerTurret', 8000, 10000, 500, 500, 0, False, 0, 0, None, [], None, None,
                      {'card_id': -1, 'data_id': 2222222, 'data_type': 35})
    with pytest.raises(UnsupportedFrame, match='own special form'):
        CrRlPolicy(loaded_crrl, actor=0).step(_make_frame(actor=0, tick=140, units=[own_turret]))


def test_mighty_miner_bomb_unknown_hp_accepted(loaded_crrl):
    """MightyMinerBomb (data_id=35000018, data_type=35) has no HP component and must not be dropped or rejected."""
    from cr_ai.env import tables as T_cr

    deck_mm = ['MightyMiner', 'BabyDragon', 'Knight', 'Tombstone', 'IceWizard', 'Poison', 'Tornado', 'BarbLog']
    bombs = [
        Unit(5002001, 0, 1, 'MightyMinerBomb', 7000, 12000, -1, -1, 0, False, 0, 0, None, [], None, None,
             {'card_id': -1, 'data_id': 35000018, 'data_type': 35}),
        Unit(5002002, 1, 1, 'MightyMinerBomb', 11000, 18000, -1, -1, 0, False, 0, 0, None, [], None, None,
             {'card_id': -1, 'data_id': 35000018, 'data_type': 35}),
    ]
    frame = _make_frame(actor=0, tick=140, elixir_milli=8000, deck=deck_mm, units=bombs)
    policy = CrRlPolicy(loaded_crrl, actor=0, sample=False, hero_cards=VALIDATED_CARDS)
    units_arr, _, _, _ = policy._build_units_and_statuses(frame, {})
    oids = set(int(x) for x in units_arr['oid'])
    assert 5002001 in oids and 5002002 in oids
    assert T_cr.unit_id('MightyMinerBomb') in set(int(x) for x in units_arr['uid'])
    assert policy.step(frame) is not None

