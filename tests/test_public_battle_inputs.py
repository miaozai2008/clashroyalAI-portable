import pytest

from cr_ai.env import tables
from cr_rl_adapter import CrRlPolicy
from enemy_ability_cost import EnemyAbilityCosts, MARKER_CARDS, MINI_PEKKA
from hero_registry import HEROES
from native_frames import NativeFrameDecoder
from test_cr_rl_adapter import _make_frame, loaded_crrl
from test_native_frames import packet


def _unit(card_id, *, owner=1, name=None, uid=5000010, buffs=()):
    from royaleviser.model import Unit

    spec = HEROES[card_id]
    name = name or spec.source
    extra = {'card_id': card_id, 'data_id': spec.characters[name], 'data_type': 34,
             'buffs': [{'buff_id': gid} for gid in buffs]}
    return Unit(uid, owner, 0, name, 9000, 22000, 900, 900, 0, False, 0, 0,
                None, [], None, None, extra)


def _buff_id(name):
    return next(gid for gid, value in tables.buff_gid_to_name().items() if value == name)


def test_enemy_skill_cost_changes_model_input_once_without_replaying_the_card(loaded_crrl):
    card_id = 203000000
    unit = _unit(card_id)
    policy = CrRlPolicy(loaded_crrl, 0)
    policy.step(_make_frame(units=[unit]))
    assert policy.opp_tracker.counts == {'Knight': 1}

    unit.extra['buffs'] = [{'buff_id': _buff_id('Knight_hero_AbilitySelfBuff')}]
    aeo = {'uid': 7000000, 'owner': 1, 'data_type': 22, 'name': 'Knight_hero_TauntAEO',
           'card_id': card_id, 'data_id': 4133291585, 'x': 9000, 'y': 22000}
    frames = []
    hook = policy.net.register_forward_pre_hook(lambda _model, args: frames.append(float(args[0]['scal'][0,14])))
    try:
        expected_before = policy.opp_tracker.elixir_estimate(125)
        policy.step(_make_frame(tick=125, units=[unit], public_objects=[aeo]))
        assert frames[-1] == pytest.approx(max(0, expected_before-2)/10)
        expected = policy.opp_tracker.elixir_estimate(130)
        policy.step(_make_frame(tick=130, units=[unit], public_objects=[aeo]))
        assert frames[-1] == pytest.approx(expected/10)
    finally:
        hook.remove()
    assert policy.opp_tracker.counts == {'Knight': 1}


def test_exact_transformation_and_delayed_public_spawn_are_separate_costs():
    tracker = EnemyAbilityCosts(tables.buff_gid_to_name())
    tomb = _unit(203000088)
    flag = _unit(203000002, uid=5000011)
    assert tracker.observe(_make_frame(units=[tomb, flag]), 1) == []
    after = _unit(203000088, name=HEROES[203000088].transformed_successor)
    fake = _unit(203000002, name='Goblin_dummy', uid=5000012, owner=0)
    assert tracker.observe(_make_frame(tick=125, units=[after, flag, fake]), 1) == [5]
    real = _unit(203000002, name='Goblin_dummy', uid=5000013)
    assert tracker.observe(_make_frame(tick=130, units=[after, real]), 1) == [1]
    assert tracker.observe(_make_frame(tick=135, units=[after, real]), 1) == []
    assert tracker.observe(_make_frame(tick=140, units=[_unit(203000002, uid=5000020), real]), 1) == []


def test_multicharge_buff_requires_a_new_public_activation_and_cooldown():
    tracker = EnemyAbilityCosts(tables.buff_gid_to_name())
    card = 26000103
    spent = _unit(card, buffs=[_buff_id('BossBandit_ability_buff')])
    idle = _unit(card)
    assert tracker.observe(_make_frame(units=[idle]), 1) == []
    assert tracker.observe(_make_frame(tick=125, units=[spent]), 1) == [1]
    assert tracker.observe(_make_frame(tick=130, units=[spent]), 1) == []
    assert tracker.observe(_make_frame(tick=140, units=[idle]), 1) == []
    assert tracker.observe(_make_frame(tick=145, units=[spent]), 1) == []
    assert tracker.observe(_make_frame(tick=160, units=[idle]), 1) == []
    assert tracker.observe(_make_frame(tick=185, units=[spent]), 1) == [1]
    assert tracker.observe(_make_frame(tick=220, units=[idle]), 1) == []
    assert tracker.observe(_make_frame(tick=250, units=[spent]), 1) == []
    assert MARKER_CARDS == HEROES.keys()


def _mini_frame(tick, max_hp, *, chef_owner=None, progress=100, target=0, measured=True):
    mini = _unit(MINI_PEKKA)
    mini.max_hp = max_hp
    frame = _make_frame(tick=tick, units=[mini])
    if chef_owner is not None:
        for u in frame.units:
            if u.team == chef_owner and u.kind in (2, 3):
                u.name = 'ChefTowerKing' if u.kind == 2 else 'ChefTower'
        if measured:
            frame.meta['tower_runtime'] = dict(schema='firstlight-towers/1', frame_tick=tick,
                sample_tick=tick, states=[dict(uid=5000000+chef_owner*3, owner=chef_owner, kind='chef',
                cooking_contribution=progress, contribution_needed=460000, target_uid=target)])
    return frame


@pytest.mark.parametrize('chef_owner', [None, 0, 1])
def test_mini_pekka_level_up_debits_once_without_an_enemy_chef_grant(chef_owner):
    tracker = EnemyAbilityCosts(tables.buff_gid_to_name())
    for tick in range(0, 66, 5):
        assert tracker.observe(_mini_frame(tick,2220,chef_owner=chef_owner,progress=tick*5000),1)==[]
    assert tracker.observe(_mini_frame(70,2443,chef_owner=chef_owner,progress=460000),1)==[1]
    assert tracker.observe(_mini_frame(75,2443,chef_owner=chef_owner,progress=460000),1)==[]
    assert tracker.observe(_mini_frame(80,2687,chef_owner=chef_owner,progress=460000),1)==[]


@pytest.mark.parametrize(('target','expected'), [(0, []), (5000010, []), (5000011, [1])])
def test_chef_rollover_uses_target_and_accepts_nonzero_overflow(target, expected):
    tracker = EnemyAbilityCosts(tables.buff_gid_to_name())
    for tick in range(0, 61, 5):
        assert tracker.observe(_mini_frame(tick,2220,chef_owner=1,progress=tick*7500),1)==[]
    assert tracker.observe(_mini_frame(65,2220,chef_owner=1,progress=460800,target=target),1)==[]
    assert tracker.observe(_mini_frame(70,2220,chef_owner=1,progress=800),1)==[]
    assert tracker.observe(_mini_frame(75,2443,chef_owner=1,progress=2500),1)==expected
    for tick in range(80, 136, 5):
        assert tracker.observe(_mini_frame(tick,2443,chef_owner=1,progress=tick*800),1)==[]
    assert tracker.observe(_mini_frame(140,2687,chef_owner=1,progress=112000),1)==([] if expected else [1])


def test_missing_enemy_chef_state_leaves_the_upgrade_unattributed():
    tracker = EnemyAbilityCosts(tables.buff_gid_to_name())
    for tick in range(0, 66, 5):
        assert tracker.observe(_mini_frame(tick,2220,chef_owner=1),1)==[]
    assert tracker.observe(_mini_frame(70,2443,chef_owner=1,measured=False),1)==[]


def test_mini_pekka_upgrade_between_decisions_reaches_the_next_tensor(loaded_crrl):
    policy = CrRlPolicy(loaded_crrl, 0)
    policy.step(_mini_frame(120,2220))
    policy.observe_public_combat(_mini_frame(125,2443))
    before = policy.opp_tracker.elixir_estimate(130)
    seen = []
    hook = policy.net.register_forward_pre_hook(lambda _net, args: seen.append(float(args[0]['scal'][0,14])))
    try:
        policy.step(_mini_frame(130,2443))
    finally:
        hook.remove()
    assert seen == pytest.approx([max(0,before-1)/10])
    assert policy.opp_tracker.counts == {'MiniPekka': 1}


def test_native_chef_snapshot_is_available_before_a_policy_decision():
    row = packet(tick=80)
    for unit in row['full_state']['units']:
        if unit['owner']==1:
            unit['name'] = 'ChefTowerKing' if unit['kind']==2 else 'ChefTower'
    row['states'] = [dict(kind='chef', uid=5000003, owner=1, cooking_contribution=460000,
                          contribution_needed=460000, target_uid=5000010)]
    frame = NativeFrameDecoder().convert(row)
    assert frame.meta['tower_runtime']['sample_tick']==80
    assert frame.meta['tower_runtime']['states']==row['states']


@pytest.mark.parametrize('deploy_ms', [0, 399])
def test_native_motion_and_exact_deploy_milliseconds_reach_model(deploy_ms, loaded_crrl):
    row = packet(tick=120)
    row['full_state']['units'].append(dict(uid=5000010, owner=0, kind=0, name='Knight',
        card_id=26000000, data_id=34000000, data_type=34, hp=900, max_hp=900,
        x=9000, y=10000, shield=0, deploy_remaining_ms=deploy_ms, velocity_per_tick=[45,-10]))
    frame = NativeFrameDecoder().convert(row)
    policy = CrRlPolicy(loaded_crrl, 0)
    obs = {}
    hook = policy.net.register_forward_pre_hook(lambda _model, args: obs.update(args[0]))
    try:
        policy.step(frame)
    finally:
        hook.remove()
    ids = obs['ent_id'][0,:,0]
    features = obs['ent_num'][0, ids==tables.unit_vocab()['Knight']][0]
    assert float(features[3]) == pytest.approx(.45, abs=.001)
    assert float(features[4]) == pytest.approx(-.10, abs=.001)
    assert float(features[7]) == pytest.approx(deploy_ms/1000, abs=.001)
