from copy import deepcopy
import pytest
from native_frames import NativeFrameDecoder,NativeFrameUnavailable,PUBLIC_RUNTIME_SCHEMA
from hero_registry import HEROES
from test_cr_rl_adapter import loaded_crrl


def packet(actor=0,tick=10,battle='one'):
    units=[]
    for uid,owner,x,y,kind,name in (
        (5000000,0,9000,3000,2,'KingTower'),(5000001,0,3500,6500,3,'PrincessTower'),
        (5000002,0,14500,6500,3,'PrincessTower'),(5000003,1,9000,29000,2,'KingTower'),
        (5000004,1,3500,25500,3,'PrincessTower'),(5000005,1,14500,25500,3,'PrincessTower')):
        units.append(dict(uid=uid,owner=owner,x=x,y=y,kind=kind,name=name,hp=1000+(uid-5000000),
            max_hp=2000+(uid-5000000),data_id=35000000+(kind==3),data_type=35,card_id=-1,shield=0))
    return dict(active=True,tick=tick,battle=battle,full_state=dict(schema='firstlight-state/1',
        owner=actor,mode=4,elixir_raw=99160,deck=[26000000,26000001,26000003,28000000,26000004,26000005,26000006,26000007],
        hand=[0,1,2,3],cycle=[4,5,6,7],units=units))


@pytest.mark.parametrize('actor',[0,1])
def test_own_resource_and_hand_only_with_both_tower_slot_orders(actor):
    f=NativeFrameDecoder().convert(packet(actor))
    assert f.players[actor].elixir_milli==9916 and f.players[actor].hand_known
    assert not f.players[1-actor].hand_known and f.players[1-actor].hand==['?']*4
    assert not f.players[1-actor].deck and not f.players[1-actor].elixir_known
    assert f.players[0].tower_hp==[1000,1001,1002]
    assert f.players[1].tower_hp==[1003,1005,1004]
    assert f.players[actor].hand==['Knight','Archer','Giant','Fireball']
    assert f.tick==10 and f.meta['local_team']==actor


def test_optional_hero_snapshot_preserves_its_match_tick_and_unknown_values():
    row=packet()
    row['full_state']['hero_runtime']={'schema':'firstlight-abilities/1','battle':'one',
        'owner':0,'frame_tick':10,'sample_tick':10,'states':[
            {'source_entity':5000006,'available':None,'phase':'unknown'}]}
    frame=NativeFrameDecoder().convert(row)
    assert frame.meta['native_battle']=='one'
    assert frame.meta['hero_runtime']==row['full_state']['hero_runtime']
    assert frame.meta['hero_runtime']['states'][0]['available'] is None


@pytest.mark.parametrize('cid',sorted(HEROES))
def test_unknown_own_hero_health_cannot_be_interpreted_as_no_hero(cid):
    spec=HEROES[cid]
    row=packet()
    row['full_state']['units'].append(dict(uid=5000006,owner=0,x=9000,y=16000,kind=0,
        name=spec.source,hp=-1,max_hp=-1,data_id=spec.source_gid,data_type=34,card_id=cid,shield=0))
    with pytest.raises(NativeFrameUnavailable,match='unknown '+spec.source+' health'):
        NativeFrameDecoder().convert(row)


def test_destroyed_towers_are_zero_and_new_battle_cannot_reuse_old_maxima():
    decoder=NativeFrameDecoder();decoder.convert(packet())
    row=packet(tick=15);row['full_state']['units']=[u for u in row['full_state']['units'] if u['uid']!=5000004]
    f=decoder.convert(row)
    assert f.players[1].tower_hp[2]==0 and f.players[1].tower_max_hp[2]==0 and f.crowns==[1,0]
    row['battle']='two';row['tick']=1
    with pytest.raises(NativeFrameUnavailable,match='all six'):decoder.convert(row)


def test_partial_hand_duplicate_units_and_unknown_tower_hp_are_refused():
    for change in ('hand','duplicate','hp'):
        row=packet()
        if change=='hand':row['full_state']['hand']=[0,1,2]
        elif change=='duplicate':row['full_state']['units'].append(deepcopy(row['full_state']['units'][0]))
        else:row['full_state']['units'][0]['hp']=-1
        with pytest.raises(NativeFrameUnavailable):NativeFrameDecoder().convert(row)


def test_unversioned_logs_do_not_use_the_legacy_shield_field():
    row=packet()
    row['full_state']['units'][0].update(shield=100,shield_runtime={'current':100,'maximum':200})
    frame=NativeFrameDecoder().convert(row)
    assert frame.units[0].extra['shield']==100
    assert 'shield_runtime' not in frame.units[0].extra
    row['full_state']['public_runtime_schema']='future'
    with pytest.raises(NativeFrameUnavailable,match='public runtime schema'):
        NativeFrameDecoder().convert(row)


@pytest.mark.parametrize('actor',[0,1])
def test_clashmaster_shield_and_buffs_reach_crrl_and_retain_unknown(actor,loaded_crrl):
    from cr_rl_adapter import CrRlPolicy

    row=packet(actor,tick=200)
    state=row['full_state']
    state['public_runtime_schema']=PUBLIC_RUNTIME_SCHEMA
    state['units'][1]['buffs']=[{'buff_id':9000003,'remaining_ms':1250}]
    state['units'].append(dict(uid=5000010,owner=1-actor,kind=0,name='DarkPrince',
        x=9000,y=16000,hp=750,max_hp=750,card_id=26000027,data_id=34000027,data_type=34,
        shield=999,shield_runtime={'current':150,'maximum':250},
        invisible_count=0,buffs=[{'buff_id':9000002,'remaining_ms':950},
                                 {'buff_id':9999999,'remaining_ms':100}]))
    decoder=NativeFrameDecoder()
    frame=decoder.convert(row)
    dp=frame.units[-1]
    assert dp.extra['shield_runtime']=={'current':150,'maximum':250}
    assert len(dp.extra['buffs'])==2

    policy=CrRlPolicy(loaded_crrl,actor,sample=False)
    units_arr,statuses,_,_=policy._build_units_and_statuses(frame,{})
    assert 'Poison' in statuses[5000010]
    assert 'IceWizardSlowDown' in statuses[5000001]
    assert 5000010 in set(int(x) for x in units_arr['oid'])
    dec=policy.step(frame)
    assert dec is not None and dec.decoded.actions

    for tick,record,expected in (
        (205,{'current':0,'maximum':250},{'current':0,'maximum':250}),
        (210,{'current':251,'maximum':250},{'current':251,'maximum':250}),
        (215,None,None),
    ):
        row['tick']=tick
        state['units'][-1]['shield_runtime']=record
        state['units'][-1]['buffs']=[]
        frame2=decoder.convert(row)
        assert frame2.units[-1].extra.get('shield_runtime')==expected
        _,st2,_,_=policy._build_units_and_statuses(frame2,{})
        assert 5000010 not in st2
