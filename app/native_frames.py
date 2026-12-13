"""Normalize coherent read-only snapshots into the existing model-input frame."""
from dataclasses import asdict

from royaleviser.model import Frame,Player,Unit,Names
from hero_registry import source_spec
from tower_telemetry import TelemetryUnavailable, select_snapshot, player_mode

PUBLIC_RUNTIME_SCHEMA = 'firstlight-clashmaster-public/1'


class NativeFrameUnavailable(ValueError):
    pass


def redact_frame(frame,actor):
    data=asdict(frame)
    data['meta']={k:v for k,v in data['meta'].items()
                  if k in ('local_team','mode','source','seq','public_runtime_schema','native_battle','public_objects')}
    hero=frame.meta.get('hero_runtime')
    if isinstance(hero,dict) and type(hero.get('owner')) is int and hero['owner']==actor:
        fields=('source_entity','source_card_id','ability_id','controller_slot','elixir_cost',
                'charges','remaining_cooldown_ms','phase','available','native_status')
        data['meta']['hero_runtime']={k:hero[k] for k in (
            'schema','battle','owner','frame_tick','sample_tick') if k in hero}
        data['meta']['hero_runtime']['states']=[{k:row[k] for k in fields if k in row}
            for row in hero.get('states',[]) if isinstance(row,dict)]
        if 'non_carriers' in hero:
            rows=hero['non_carriers']
            fields=('source_entity','source_card_id','controller_source_entity','superseded_by')
            data['meta']['hero_runtime']['non_carriers']=[{k:row[k] for k in fields if k in row}
                if isinstance(row,dict) else None for row in rows] if isinstance(rows,list) else None
    if 'evolution_runtime' in frame.meta:
        evolution=frame.meta['evolution_runtime']
        data['meta']['evolution_runtime']=None
        if isinstance(evolution,dict) and type(evolution.get('owner')) is int and evolution['owner']==actor:
            data['meta']['evolution_runtime']={k:evolution[k] for k in (
                'schema','owner','battle','sample_tick') if k in evolution}
            slots=evolution.get('slots')
            data['meta']['evolution_runtime']['slots']=[
                {k:slot[k] for k in ('deck_slot','card_id','form','progress','required') if k in slot}
                if isinstance(slot,dict) else None for slot in slots] if isinstance(slots,list) else None
    if 'hero_loadout' in frame.meta:
        loadout=frame.meta['hero_loadout']
        data['meta']['hero_loadout']=None
        if isinstance(loadout,dict) and type(loadout.get('owner')) is int and loadout['owner']==actor:
            data['meta']['hero_loadout']={k:loadout[k] for k in (
                'schema','owner','battle','sample_tick') if k in loadout}
            slots=loadout.get('slots')
            data['meta']['hero_loadout']['slots']=[
                {k:slot[k] for k in ('deck_slot','base_card_id','card_id','spell') if k in slot}
                if isinstance(slot,dict) else None for slot in slots] if isinstance(slots,list) else None
    for player in data['players']:
        if player['team']!=actor:
            for key in ('hand','deck','cycle','heroes','evo','abilities','ability_cooldowns'):
                player[key]=[]
            player['next_card']=None; player['hand_known']=False; player['deck_known']=False
            player['elixir_milli']=0; player['elixir_known']=False
    return data


class NativeFrameDecoder:
    def __init__(self):
        self.names=Names.live();self.battle=None;self.tick=-1;self.towers={};self.sequence=0

    def reset(self):
        self.battle=None;self.tick=-1;self.towers={}

    def convert(self,row):
        state=row['full_state'];tick=row['tick'];battle=row['battle']
        if state.get('schema')!='firstlight-state/1' or not row.get('active'):
            raise NativeFrameUnavailable('unsupported/inactive native snapshot')
        if not player_mode(state.get('mode')):
            raise NativeFrameUnavailable('not an active player battle')
        public_schema=state.get('public_runtime_schema')
        if public_schema not in (None,PUBLIC_RUNTIME_SCHEMA):
            raise NativeFrameUnavailable('unsupported public runtime schema')
        actor=state['owner'];deck=state['deck'];hand=state['hand'];cycle=state['cycle']
        if actor not in (0,1) or len(deck)!=8 or len(hand)!=4 or not cycle:
            raise NativeFrameUnavailable('incomplete own deck/hand/cycle')
        if any(type(i)!=int or not 0<=i<8 for i in hand+cycle):
            raise NativeFrameUnavailable('invalid own hand/cycle index')
        if not 0<=state['elixir_raw']<=100000:
            raise NativeFrameUnavailable('invalid own resource')
        if battle!=self.battle or tick<self.tick:self.reset()
        self.battle=battle;self.tick=tick
        units=[];current_towers={};uids=set()
        for record in state['units']:
            uid=record['uid'];owner=record['owner'];kind=record['kind']
            if uid in uids or owner not in (0,1):raise NativeFrameUnavailable('invalid public unit identity')
            uids.add(uid)
            if (owner==actor and source_spec(record.get('card_id'),record.get('name'),
                    record.get('data_id'),record.get('data_type')) and
                (record['hp']<0 or record['max_hp']<=0)):
                raise NativeFrameUnavailable(f'unknown {record["name"]} health; do not treat the source as absent')
            if kind in (2,3):
                if not 5000000<=uid<=5000005:raise NativeFrameUnavailable('unexpected tower UID')
                slot=0 if kind==2 else (1 if (owner==0)==(record['x']<9000) else 2)
                key=(owner,slot)
                if key in current_towers:raise NativeFrameUnavailable('duplicate tower slot')
                if record['hp']<0 or record['max_hp']<=0:raise NativeFrameUnavailable('unknown live tower HP')
                current_towers[key]=(record['hp'],record['max_hp'])
            extra={'card_id':record['card_id'],'data_id':record['data_id'],'data_type':record['data_type'],
                   'shield':record['shield'],'source':'firstlight-state/1'}
            deploy=record.get('deploy_remaining_ms')
            if type(deploy) is int and 0 <= deploy <= 60000:
                extra['deploy_remaining_ms']=deploy
            velocity=record.get('velocity_per_tick')
            if (isinstance(velocity,list) and len(velocity)==2 and
                    all(type(value) is int and abs(value)<=1000 for value in velocity) and
                    sum(value*value for value in velocity)<=1000**2):
                extra['velocity_per_tick']=velocity
            if public_schema:
                extra['shield_runtime']=record.get('shield_runtime')
                extra['invisible_count']=record.get('invisible_count')
                extra['buffs']=record.get('buffs')
            units.append(Unit(uid=uid,team=owner,kind=kind,name=record['name'],x=record['x'],y=record['y'],
                hp=record['hp'],max_hp=record['max_hp'],radius=0,flying=False,
                deploy_ticks=(extra.get('deploy_remaining_ms',0)+49)//50,
                stun_ticks=0,target=None,path=[],direction=None,state=None,
                extra=extra))
        if len(self.towers)!=6 and len(current_towers)!=6:
            raise NativeFrameUnavailable('need all six towers before accepting a new battle')
        self.towers.update(current_towers)
        hp=[[current_towers.get((owner,slot),(0,0))[0] for slot in range(3)] for owner in (0,1)]
        maximum=[[current_towers.get((owner,slot),(0,0))[1] for slot in range(3)] for owner in (0,1)]
        crowns=[3 if hp[1-owner][0]==0 else sum(v==0 for v in hp[1-owner][1:]) for owner in (0,1)]
        players=[]
        names=[self.names.name_of(cid) for cid in deck]
        for owner in (0,1):
            own=owner==actor
            players.append(Player(team=owner,elixir_milli=state['elixir_raw']//10 if own else 0,
                elixir_known=own,hand=[names[i] for i in hand] if own else ['?']*4,hand_known=own,
                next_card=names[cycle[0]] if own else None,cycle=[names[i] for i in cycle[1:]] if own else [],
                deck=names if own else [],deck_known=own,crowns=crowns[owner],tower_hp=hp[owner],
                tower_max_hp=maximum[owner],king_active=None))
        self.sequence+=1
        meta={'source':'firstlight-native','seq':self.sequence,'local_team':actor,'mode':state['mode'],
              'native_battle':battle}
        if public_schema:
            meta['public_runtime_schema']=public_schema
        if 'hero_runtime' in state:
            meta['hero_runtime']=state['hero_runtime']
        if 'hero_loadout' in state:
            meta['hero_loadout']=state['hero_loadout']
        if 'evolution_runtime' in state:
            meta['evolution_runtime']=state['evolution_runtime']
        raw_public_objects=state.get('public_objects')
        if isinstance(raw_public_objects,list):
            public_objects=[]
            seen_po=set()
            for obj in raw_public_objects:
                if not isinstance(obj,dict):
                    continue
                po_uid=obj.get('uid'); po_owner=obj.get('owner'); po_type=obj.get('data_type')
                po_name=obj.get('name'); po_x=obj.get('x'); po_y=obj.get('y'); po_did=obj.get('data_id')
                if (type(po_uid) is not int or po_uid<=0 or po_uid in seen_po or
                    po_owner not in (0,1) or po_type not in (10,22) or
                    not isinstance(po_name,str) or not po_name or
                    type(po_x) is not int or type(po_y) is not int or
                    type(po_did) is not int or po_did<=0):
                    continue
                seen_po.add(po_uid)
                entry={'uid':po_uid,'data_id':po_did,'data_type':po_type,
                       'card_id':obj.get('card_id',-1) if type(obj.get('card_id')) is int else -1,
                       'owner':po_owner,'name':po_name,'x':po_x,'y':po_y}
                if type(obj.get('dest_x')) is int and type(obj.get('dest_y')) is int:
                    entry['dest_x']=obj['dest_x']; entry['dest_y']=obj['dest_y']
                if type(obj.get('terminal')) is int and obj['terminal'] in (0,1):
                    entry['terminal']=obj['terminal']
                public_objects.append(entry)
            meta['public_objects']=public_objects
        frame=Frame(tick=tick,tick_ms=50,units_per_tile=1000,players=players,units=units,spells=[],
            overtime=tick>=3600,game_over=False,winner=-1,crowns=crowns,
            meta=meta)
        if 'states' in row:
            try:
                meta['tower_runtime']=select_snapshot([(0,row)],frame,0,0)
            except TelemetryUnavailable:
                meta['tower_runtime']=None
        return frame


