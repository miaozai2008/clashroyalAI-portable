from copy import deepcopy
import pytest

from royaleviser.model import Frame, Player, Unit
from tower_telemetry import select_snapshot, select_clock, TelemetryUnavailable


@pytest.mark.parametrize('standalone',[True,False])
def test_view_notice_discards_previous_player_snapshot(standalone):
    import json
    from types import SimpleNamespace
    from tower_telemetry import NativeTowerReader
    from test_native_frames import packet
    reader=NativeTowerReader(full_state=True,standalone=standalone)
    playing=dict(packet(),kind='tower_runtime',mode=4,generation=1)
    watching=dict(kind='view_mode',mode=4,active=False,reason='no_local_seat',generation=1)
    reader.process=SimpleNamespace(stdout=map(json.dumps,[playing,watching]))
    reader.stopping=True
    reader._read()
    assert not reader.error and reader.viewing
    assert not reader.full_active and reader.full_snapshot() is None and not reader.history
    if standalone:
        assert reader.observations.get_nowait()[1]==playing
        assert reader.observations.get_nowait()[1]==watching


def special(actor=0):
    deck = ['Knight', 'Archer', 'Giant', 'Fireball', 'Goblins', 'SpearGoblins', 'Bomber', 'Skeletons']
    players = []
    for owner in (0, 1):
        own = owner == actor
        players.append(Player(
            team=owner,
            elixir_milli=8000 if own else 0,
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
    units = [
        Unit(10, 0, 2, 'KingTower', 9000, 3000, 4824, 4824, 0, False, 0, 0, None, [], None, None, {}),
        Unit(1, 0, 3, 'DaggerDuchess', 3500, 6500, 3052, 3052, 0, False, 0, 0, None, [], None, None, {}),
        Unit(2, 0, 3, 'DaggerDuchess', 14500, 6500, 3052, 3052, 0, False, 0, 0, None, [], None, None, {}),
        Unit(3, 1, 2, 'ChefTowerKing', 9000, 29000, 4824, 4824, 0, False, 0, 0, None, [], None, None, {}),
        Unit(4, 1, 3, 'ChefTower', 14500, 25500, 3052, 3052, 0, False, 0, 0, None, [], None, None, {}),
        Unit(5, 1, 3, 'ChefTower', 3500, 25500, 3052, 3052, 0, False, 0, 0, None, [], None, None, {}),
    ]
    return Frame(
        tick=200, tick_ms=50, units_per_tile=1000,
        players=players, units=units, spells=[],
        overtime=False, game_over=False, winner=-1, crowns=[0, 0], meta={},
    )


def states():
    return [
        dict(uid=1,owner=0,kind='dagger',charge_count=2,max_charge_count=8,
             recharge_elapsed_ms=450,recharge_duration_ms=900),
        dict(uid=2,owner=0,kind='dagger',charge_count=8,max_charge_count=8,
             recharge_elapsed_ms=0,recharge_duration_ms=900),
        dict(uid=3,owner=1,kind='chef',start_delay_remaining_ms=1400,start_delay_duration_ms=7000,
             cooking_contribution=230000,contribution_needed=460000,throw_delay_remaining_ms=-1,target_uid=0),
    ]


def row(tick=200,battle='a'):
    return dict(active=True,tick=tick,battle=battle,states=states())


def test_native_clock_uses_only_fresh_observed_ticks():
    f=special()
    assert select_clock([(10.1,row(202))],f,10,10.15)['tick']==202
    assert select_clock([],f,10,10.1) is None
    assert select_clock([(10,row())],f,10,10.16) is None
    assert select_clock([(10.8,row(214))],f,10,10.8) is None
    for tick in (199,215):
        assert select_clock([(10,row(tick))],f,10,10.01) is None
    assert select_clock([(10,dict(active=False))],f,10,10.01) is None


def test_exact_and_recent_past_tick_are_aligned_but_future_or_old_are_not():
    f=special()
    assert select_snapshot([(10,row())],f,10,10.1)['age_ticks']==0
    assert select_snapshot([(10,row(198))],f,10,10.1)['age_ticks']==2
    for tick in (197,201):
        with pytest.raises(TelemetryUnavailable): select_snapshot([(10,row(tick))],f,10,10.1)
    with pytest.raises(TelemetryUnavailable): select_snapshot([(8,row())],f,10,10.1)


def test_wrong_owner_missing_living_tower_and_duplicate_identity_are_refused():
    for changed in ('owner','missing','duplicate'):
        r=row()
        if changed=='owner': r['states'][0]['owner']=1
        elif changed=='missing': r['states'].pop(0)
        else: r['states'].append(deepcopy(r['states'][0]))
        with pytest.raises(TelemetryUnavailable): select_snapshot([(10,r)],special(),10,10.1)


def test_previous_battle_snapshot_cannot_supply_the_next_match():
    f=special()
    with pytest.raises(TelemetryUnavailable):
        select_snapshot([(10,row()),(10.1,row(3,'new'))],f,10.1,10.2)


def test_destroyed_tower_does_not_require_a_live_action_object():
    f=special(); f.units=[u for u in f.units if u.uid!=1]
    r=row(); r['states'].pop(0)
    assert len(select_snapshot([(10,r)],f,10,10.1)['states'])==2
