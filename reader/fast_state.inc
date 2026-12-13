// Pinned, external read-only snapshot of exactly the fields consumed by the
// existing online bridge. No game code executes here. No opponent private data.
// Identity table is also used by the game-thread command validator.
#include "hero_registry.h"
#define HERO_READ rd
#include "hero_membership.inc"
#undef HERO_READ
#include "clashmaster_public.inc"
typedef struct {
    uint64_t ability;
    uint32_t uid;
    int card,discriminator;
} HeroInstance;

typedef struct {
    HeroInstance instance;
    int controller_slot,cost,charges,cooldown,status;
} FastHero;

typedef struct {
    HeroInstance instance;
    uint32_t controller_source_uid, superseded_by;
} FastNonCarrier;

// Only remember loss of eligibility observed on a coherent published frame.
// Never reuse a previous controller, charge count or readiness.
static FastNonCarrier retired[MAX_OBJECTS];
static int retired_count,retired_owner;
static uint32_t previous_handoff(const HeroInstance *unit,int owner) {
    if(owner!=retired_owner) return 0;
    for(int i=0;i<retired_count;i++) {
        const HeroInstance *old=&retired[i].instance;
        if(old->uid==unit->uid && old->card==unit->card && old->ability==unit->ability &&
           old->discriminator==unit->discriminator)
            return retired[i].controller_source_uid ? retired[i].controller_source_uid : retired[i].superseded_by;
    }
    return 0;
}

// A verified controller can supersede an earlier deployment of the same
// equipped card. The command guard also requires its exact discriminator.
static uint32_t matching_controller_source(const HeroInstance *unbound,const FastHero *heroes,int count) {
    const HeroInstance *bound=NULL;
    for(int i=0;i<count;i++) {
        const HeroInstance *candidate=&heroes[i].instance;
        if(candidate->card!=unbound->card) continue;
        if(bound) return 0;
        bound=candidate;
    }
    if(!bound || bound->ability!=unbound->ability || bound->discriminator==unbound->discriminator) return 0;
    return bound->uid;
}

#define MAX_PUBLIC_OBJECTS 256
typedef struct {
    uint32_t uid,data_id;
    int32_t owner,data_type,card_id,x,y;
    int32_t dest_x,dest_y,has_dest,terminal;
    char name[96];
} FastPublicObject;

typedef struct {
    uint32_t uid,data_id;
    int32_t owner,kind,data_type,card_id,x,y,hp,max_hp;
    int32_t shield_current,shield_maximum,invisible_count,effect_count,effect_start;
    int32_t deploy_remaining_ms,vx,vy,has_velocity;
    char name[96];
} FastObject;
static int native_string(uint64_t address,char *out,size_t cap) {
    int32_t length=word(address+4);
    if(length<1 || length>=(int32_t)cap) return 0;
    uint64_t text=length<8?address+8:ptr(address+8);
    if(!rd(text,out,(size_t)length)) return 0;
    out[length]=0;
    for(int i=0;i<length;i++) {
        unsigned char c=(unsigned char)out[i];
        if(!((c>='A' && c<='Z') || (c>='a' && c<='z') ||
             (c>='0' && c<='9') || c=='_' || c=='-' || c=='.')) return 0;
    }
    return 1;
}
#include "clashmaster_evolution.inc"
typedef struct {
    int32_t card;
    char spell[96];
} FastHeroForm;

static int read_own_hero_forms(uint64_t slots,const int32_t *deck_ids,FastHeroForm *forms) {
    for(int i=0;i<8;i++) {
        uint64_t slot=ptr(slots+(uint64_t)i*8);
        int flags=deck_slot_flags(slot,deck_ids[i]);
        if(flags<0) return 0;
        if(!(flags&2)) continue;
        uint64_t form=deck_form_data(slot,2);
        int32_t card=word(form+0x40);
        if(card<=0 || !native_string(form+0x28,forms[i].spell,sizeof(forms[i].spell))) return 0;
        forms[i].card=card;
    }
    return 1;
}

typedef struct {
    int owner,elixir_raw,mode,count,cycle_count,public_object_count;
    int32_t deck_ids[8],hand[4],cycle[8];
    FastObject units[MAX_OBJECTS];
    FastPublicObject public_objects[MAX_PUBLIC_OBJECTS];
    int effect_count;
    PublicEffect effects[MAX_PUBLIC_EFFECTS];
    int has_hero,hero_count,non_carrier_count;
    FastHero heroes[2];
    FastNonCarrier non_carriers[MAX_OBJECTS];
    int evolution_known;
    FastEvolution evolutions[8];
    int hero_forms_known;
    FastHeroForm hero_forms[8];
} FastState;
static FastState fast_a,fast_b;
static const char *fast_error="not_sampled";
static int fast_snapshot(const Battle *b,FastState *s) {
    memset(s,0,sizeof(*s));
    uint64_t singleton=ptr(base+0x1b7d210);
    s->mode=word(singleton+8);
    if(s->mode!=PLAYER_MODE) { fast_error="not_playing";return 0; }
    if(!own_elixir(b,&s->owner,&s->elixir_raw)) { fast_error="own_resource";return 0; }
    uint64_t player=ptr(b->state+0xe0+(uint64_t)s->owner*8);
    uint64_t deck=ptr(b->state+0x88+(uint64_t)s->owner*8),slots=ptr(deck+0x20);
    if(!player || !deck || word(deck+0x2c)!=8 || word(deck+0x28)<8 ||
       word(deck+0x28)>32) { fast_error="own_deck";return 0; }
    for(int i=0;i<8;i++) {
        uint64_t slot=ptr(slots+(uint64_t)i*8),data=ptr(slot+0x10);
        s->deck_ids[i]=word(data+0x40);
        if(s->deck_ids[i]<=0) { fast_error="own_card_id";return 0; }
        if(hero_spec(s->deck_ids[i])) s->has_hero=1;
    }
    if(word(player+0x21c)!=4 || !rd(ptr(player+0x210),s->hand,sizeof(s->hand))) {
        fast_error="own_hand";return 0;
    }
    s->cycle_count=word(player+0x22c);
    if(s->cycle_count<1 || s->cycle_count>8 ||
       !rd(ptr(player+0x220),s->cycle,(size_t)s->cycle_count*4)) {
        fast_error="own_cycle";return 0;
    }
    for(int i=0;i<4;i++) if(s->hand[i]<0 || s->hand[i]>=8) { fast_error="own_hand_slot";return 0; }
    for(int i=0;i<s->cycle_count;i++) if(s->cycle[i]<0 || s->cycle[i]>=8) { fast_error="own_cycle_slot";return 0; }
    s->evolution_known=read_own_evolutions(player,slots,s->deck_ids,s->evolutions);
    s->hero_forms_known=read_own_hero_forms(slots,s->deck_ids,s->hero_forms);
    if(s->hero_forms_known)
        for(int i=0;i<8;i++) if(hero_spec(s->hero_forms[i].card)) s->has_hero=1;
    int tower_mask=0;
    for(int i=0;i<b->count;i++) {
        uint64_t object_address=b->objects[i],data=ptr(object_address+0x48);
        // LogicData::getType -> data+0x10 (table), table+0x84 (type).
        // 34=Character, 35=Building, 10=Projectile, 22=AreaEffectObject.
        int type=word(ptr(data+0x10)+0x84);
        if(type==10 || type==22) {
            if(s->public_object_count>=MAX_PUBLIC_OBJECTS) continue;
            FastPublicObject po;
            memset(&po,0,sizeof(po));
            if(!rd(object_address+8,&po.uid,4) || !po.uid ||
               !rd(data+0x40,&po.data_id,4) || !po.data_id ||
               !native_string(data+0x28,po.name,sizeof(po.name))) continue;
            po.data_type=type;
            po.owner=word(object_address+0x78);
            po.x=word(object_address+0x7c);
            po.y=word(object_address+0x80);
            po.card_id=word(object_address+0xac);
            if(po.owner<0 || po.owner>1 ||
               po.x< -5000 || po.x>23000 || po.y< -5000 || po.y>37000) continue;
            po.terminal=-1;
            if(type==10 && read_public_projectile(object_address,&po.dest_x,&po.dest_y,&po.terminal))
                po.has_dest=1;
            s->public_objects[s->public_object_count++]=po;
            continue;
        }
        if(type!=34 && type!=35) continue;
        FastObject *o=&s->units[s->count];
        if(!rd(object_address+8,&o->uid,4) || !o->uid ||
           !rd(data+0x40,&o->data_id,4) || !o->data_id ||
           !native_string(data+0x28,o->name,sizeof(o->name))) {
            fast_error="public_identity";return 0;
        }
        o->data_type=type;o->owner=word(object_address+0x78);
        o->x=word(object_address+0x7c);o->y=word(object_address+0x80);
        o->card_id=word(object_address+0xac);o->kind=type==34?0:1;
        if(o->owner<0 || o->owner>1 || o->x< -5000 || o->x>23000 || o->y< -5000 || o->y>37000) {
            fast_error="public_coordinates";return 0;
        }
        if(o->uid>=5000000 && o->uid<=5000005) {
            int slot=(int)o->uid-5000000;
            if(tower_mask&(1<<slot)) { fast_error="duplicate_tower";return 0; }
            tower_mask|=1<<slot;o->kind=(slot==0 || slot==3)?2:3;
        }
        o->hp=-1;o->max_hp=-1;
        o->deploy_remaining_ms=-1;
        if(o->kind<2 && ptr(object_address)==base+PUBLIC_CHARACTER_VTABLE) {
            int32_t deploy=word(object_address+0x15c);
            if(deploy>=0 && deploy<=60000) o->deploy_remaining_ms=deploy;
            o->has_velocity=read_public_velocity(b,object_address,o->uid,o->x,o->y,&o->vx,&o->vy);
        }
        o->shield_current=-1;o->shield_maximum=-1;
        o->invisible_count=-1;o->effect_count=-1;
        uint64_t components=ptr(object_address+0x18);
        int count=word(object_address+0x24),capacity=word(object_address+0x20);
        if(count<0 || capacity<count || capacity>64) { fast_error="public_components";return 0; }
        if(count>2) {
            uint64_t hp=ptr(components+16);
            if(hp && ptr(hp+8)==object_address) {
                o->hp=word(hp+0x10);o->max_hp=word(hp+0x14);
                if(o->max_hp<0 || o->max_hp>10000000 || o->hp>10000000) { fast_error="public_hp";return 0; }
                read_public_shield(hp,&o->shield_current,&o->shield_maximum);
            }
        }
        if(count>3) {
            o->effect_start=s->effect_count;
            o->effect_count=read_public_effects(ptr(components+24),object_address,
                &o->invisible_count,s->effects+s->effect_count,MAX_PUBLIC_EFFECTS-s->effect_count);
            if(o->effect_count>=0) s->effect_count+=o->effect_count;
        }
        s->count++;
    }
    if(s->has_hero) {
        for(int i=0;i<s->count;i++) {
            FastObject *o=&s->units[i];
            const HeroSpec *spec=hero_spec(o->card_id);
            const HeroSource *identity=hero_source(o->card_id,o->data_id);
            if(o->owner!=s->owner || o->data_type!=34 || o->hp<=0 || !spec || !identity ||
               strcmp(o->name,identity->name)) continue;
            int equipped=0;
            for(int slot=0;slot<8;slot++)
                if(s->deck_ids[slot]==o->card_id ||
                   (s->hero_forms_known && s->hero_forms[slot].card==o->card_id)) equipped=1;
            if(!equipped) continue;
            uint64_t object_address=0;
            for(int j=0;j<b->count;j++) if((uint32_t)word(b->objects[j]+8)==o->uid) {
                if(object_address) { fast_error="hero_source_ambiguous";return 0; }
                object_address=b->objects[j];
            }
            uint64_t data=ptr(object_address+0x48),ability=ptr(data+0x710);
            int cost=word(ability+0xb4),discriminator;
            if(!object_address || !ability || cost<0 || cost>10 ||
               !rd(object_address+0x98,&discriminator,sizeof(discriminator))) {
                fast_error="hero_static_identity";return 0;
            }
            FastHero hero;
            memset(&hero,0,sizeof(hero));
            hero.instance.ability=ability;
            hero.instance.uid=o->uid;
            hero.instance.card=spec->card;
            hero.instance.discriminator=discriminator;
            hero.cost=cost;
            int matched=0;
            for(int slot=0;slot<2;slot++) {
                uint64_t controller=ptr(player+0x3a0+(uint64_t)slot*8),controller_data=ptr(controller+0x90);
                int controller_discriminator;
                if(ptr(controller)!=base+0x1a51c30 || ptr(controller+0x20)!=player ||
                   !rd(controller+0x68,&controller_discriminator,sizeof(controller_discriminator)) ||
                   controller_discriminator!=discriminator || ptr(controller_data+0x710)!=ability) continue;
                if(spec->require_membership && (word(ability+0xb0)!=spec->max_charges ||
                   !hero_controller_contains(controller,object_address))) continue;
                if(matched++) { fast_error="hero_controller_ambiguous";return 0; }
                hero.controller_slot=slot;
                hero.charges=word(controller+0x80);hero.cooldown=word(controller+0x78);
                hero.status=word(controller+0x98);
                if(hero.charges<0 || hero.charges>spec->max_charges || hero.cooldown<0 || hero.cooldown>600000 ||
                   hero.status<0 || hero.status>13) { fast_error="hero_runtime_value";return 0; }
            }
            uint32_t successor=previous_handoff(&hero.instance,s->owner);
            if(!matched) {
                s->non_carriers[s->non_carrier_count++].instance=hero.instance;
                continue;
            }
            if(successor) { fast_error="hero_controller_reverted";return 0; }
            if(s->hero_count>=2) { fast_error="hero_source_count";return 0; }
            for(int j=0;j<s->hero_count;j++) if(s->heroes[j].controller_slot==hero.controller_slot ||
                                                 s->heroes[j].instance.card==hero.instance.card) {
                fast_error="hero_controller_shared";return 0;
            }
            s->heroes[s->hero_count++]=hero;
        }
        for(int i=0;i<s->non_carrier_count;i++) {
            FastNonCarrier *unit=&s->non_carriers[i];
            unit->controller_source_uid=matching_controller_source(&unit->instance,s->heroes,s->hero_count);
            if(unit->controller_source_uid) continue;
            // The newest unit may die first. Only an already witnessed handoff
            // with no remaining live successor permits an unbound older unit.
            unit->superseded_by=previous_handoff(&unit->instance,s->owner);
            if(!unit->superseded_by) { fast_error="hero_controller_unavailable";return 0; }
            for(int j=0;j<s->count;j++) if(s->units[j].uid==unit->superseded_by && s->units[j].hp!=0) {
                fast_error="hero_controller_unavailable";return 0;
            }
            for(int j=0;j<s->hero_count;j++) if(s->heroes[j].instance.card==unit->instance.card) {
                fast_error="hero_controller_ambiguous";return 0;
            }
        }
    }
    // Towers can legitimately vanish after destruction. The host retains only
    // identities/maxima already observed earlier in this same battle.
    return 1;
}
static void print_fast_state(const FastState *s,int tick,uint64_t battle_id) {
    printf(",\"full_state\":{\"schema\":\"firstlight-state/1\",\"owner\":%d,\"elixir_raw\":%d,\"mode\":%d,\"deck\":[",
           s->owner,s->elixir_raw,s->mode);
    for(int i=0;i<8;i++) printf("%s%d",i?",":"",s->deck_ids[i]);
    printf("],\"hand\":[");
    for(int i=0;i<4;i++) printf("%s%d",i?",":"",s->hand[i]);
    printf("],\"cycle\":[");
    for(int i=0;i<s->cycle_count;i++) printf("%s%d",i?",":"",s->cycle[i]);
    printf("],\"evolution_runtime\":");
    if(!s->evolution_known) printf("null");
    else {
        printf("{\"schema\":\"firstlight-evolution/1\",\"owner\":%d,\"battle\":\"%"PRIx64
               "\",\"sample_tick\":%d,\"slots\":[",s->owner,battle_id,tick);
        const char *sep="";
        for(int i=0;i<8;i++) {
            const FastEvolution *e=&s->evolutions[i];
            if(!e->required) continue;
            printf("%s{\"deck_slot\":%d,\"card_id\":%d,\"form\":\"%s\",\"progress\":%d,\"required\":%d}",
                   sep,i,s->deck_ids[i],e->form,e->progress,e->required);
            sep=",";
        }
        printf("]}");
    }
    printf(",\"hero_loadout\":");
    if(!s->hero_forms_known) printf("null");
    else {
        printf("{\"schema\":\"firstlight-hero-loadout/1\",\"owner\":%d,\"battle\":\"%"PRIx64
               "\",\"sample_tick\":%d,\"slots\":[",s->owner,battle_id,tick);
        const char *sep="";
        for(int i=0;i<8;i++) {
            const FastHeroForm *form=&s->hero_forms[i];
            if(!form->card) continue;
            printf("%s{\"deck_slot\":%d,\"base_card_id\":%d,\"card_id\":%d,\"spell\":\"%s\"}",
                   sep,i,s->deck_ids[i],form->card,form->spell);
            sep=",";
        }
        printf("]}");
    }
    printf(",\"public_runtime_schema\":\"firstlight-clashmaster-public/1\",\"units\":[");
    for(int i=0;i<s->count;i++) {
        const FastObject *o=&s->units[i];
        printf("%s{\"uid\":%u,\"data_id\":%u,\"data_type\":%d,\"card_id\":%d,\"owner\":%d,\"kind\":%d,"
               "\"name\":\"%s\",\"x\":%d,\"y\":%d,\"hp\":%d,\"max_hp\":%d",
               i?",":"",o->uid,o->data_id,o->data_type,o->card_id,o->owner,o->kind,o->name,o->x,o->y,o->hp,o->max_hp);
        if(o->deploy_remaining_ms>=0) printf(",\"deploy_remaining_ms\":%d",o->deploy_remaining_ms);
        if(o->has_velocity) printf(",\"velocity_per_tick\":[%d,%d]",o->vx,o->vy);
        if(o->shield_current<0) printf(",\"shield\":null,\"shield_runtime\":null");
        else printf(",\"shield\":%d,\"shield_runtime\":{\"current\":%d,\"maximum\":%d}",
            o->shield_current,o->shield_current,o->shield_maximum);
        printf(",\"invisible_count\":");
        if(o->invisible_count<0) printf("null");
        else printf("%d",o->invisible_count);
        printf(",\"buffs\":");
        if(o->effect_count<0) printf("null");
        else {
            putchar('[');
            for(int j=0;j<o->effect_count;j++) {
                const PublicEffect *effect=&s->effects[o->effect_start+j];
                printf("%s{\"buff_id\":%u,\"remaining_ms\":%d}",j?",":"",
                    effect->id,effect->remaining_ms);
            }
            putchar(']');
        }
        putchar('}');
    }
    printf("],\"public_objects\":[");
    for(int i=0;i<s->public_object_count;i++) {
        const FastPublicObject *po=&s->public_objects[i];
        printf("%s{\"uid\":%u,\"data_id\":%u,\"data_type\":%d,\"card_id\":%d,\"owner\":%d,"
               "\"name\":\"%s\",\"x\":%d,\"y\":%d",
               i?",":"",po->uid,po->data_id,po->data_type,po->card_id,po->owner,po->name,po->x,po->y);
        if(po->has_dest)
            printf(",\"dest_x\":%d,\"dest_y\":%d,\"terminal\":%d",po->dest_x,po->dest_y,po->terminal);
        putchar('}');
    }
    putchar(']');
    if(s->has_hero) {
        printf(",\"hero_runtime\":{\"schema\":\"firstlight-abilities/1\",\"battle\":\"%"PRIx64"\","
               "\"owner\":%d,\"frame_tick\":%d,\"sample_tick\":%d,\"states\":[",battle_id,s->owner,tick,tick);
        for(int i=0;i<s->hero_count;i++) {
            const FastHero *hero=&s->heroes[i];
            const HeroSpec *spec=hero_spec(hero->instance.card);
            const char *phase="unknown",*available="null";
            if(hero->status==2 && hero->charges>0 && hero->cooldown==0) {phase="ready";available="true";}
            else if(hero->status==6 && hero->charges==0) {phase="exhausted";available="false";}
            // Pinned controller state 7 is the ability-active reason (the
            // source+0x1e4 branch at 0x10a4004). GoldenKnight keeps it after
            // spending the charge; it is not an unknown/ready button.
            else if(hero->status==7 && (hero->charges==0 || spec->require_membership)) {phase="active";available="false";}
            else if(hero->status==9 && hero->charges>0 && hero->cooldown==0) {phase="ready";available="false";}
            // Status 8 follows the positive controller+0x78 timer in the pinned
            // update routine. Keep other reasons unknown until verified.
            else if(hero->status==8 && hero->cooldown>0 && hero->charges>0) {phase="cooldown";available="false";}
            else if(spec->require_membership && hero->status==10) {phase="casting";available="false";}
            else if(spec->require_membership && (hero->status==3 || hero->status==4 ||
                    hero->status==11 || hero->status==12 || hero->status==13)) {phase="unavailable";available="false";}
            printf("%s{\"source_entity\":%u,\"source_card_id\":%d,\"ability_id\":\"%s\","
                   "\"controller_slot\":%d,\"elixir_cost\":%d,\"charges\":%d,\"remaining_cooldown_ms\":%d,"
                   "\"phase\":\"%s\",\"available\":%s,\"native_status\":%d}",i?",":"",hero->instance.uid,spec->card,spec->ability,
                   hero->controller_slot,hero->cost,hero->charges,hero->cooldown,phase,available,hero->status);
        }
        putchar(']');
        if(s->non_carrier_count) {
            printf(",\"non_carriers\":[");
            for(int i=0;i<s->non_carrier_count;i++) {
                const FastNonCarrier *unit=&s->non_carriers[i];
                printf("%s{\"source_entity\":%u,\"source_card_id\":%d,",i?",":"",unit->instance.uid,unit->instance.card);
                if(unit->controller_source_uid) printf("\"controller_source_entity\":%u}",unit->controller_source_uid);
                else printf("\"superseded_by\":%u}",unit->superseded_by);
            }
            putchar(']');
        }
        putchar('}');
    }
    putchar('}');
}
