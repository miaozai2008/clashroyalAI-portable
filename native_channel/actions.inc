// Null's Royale 16.635.1 only. These callbacks run on the client game thread.
// Layout references: ClashMaster 22dbca03 (MIT, docs/ClashMaster-LICENSE.txt),
// NativeCardSelection, plus the Portable registry. The live client has its own
// shared action context, distinct from the replay command parser's context.
#include "../reader/hero_registry.h"
static uintptr_t base;
// Copy small fields on the current thread only. No /proc/self/mem handle,
// no other process and no unchecked dereference of a stale game object.
static int field_pipe[2]={-1,-1};
static bool rd(uintptr_t address,void *dst,size_t bytes) {
    if(address<4096 || !bytes || bytes>16) return false;
    if(TEMP_FAILURE_RETRY(write(field_pipe[1],reinterpret_cast<const void *>(address),bytes))!=(ssize_t)bytes)
        return false;
    return TEMP_FAILURE_RETRY(read(field_pipe[0],dst,bytes))==(ssize_t)bytes;
}
static uintptr_t ptr(uintptr_t address) {
    uintptr_t p;
    return rd(address,&p,sizeof(p)) ? p : 0;
}
static int word(uintptr_t address) {
    int32_t n;
    return rd(address,&n,4) ? n : -1;
}
#define HERO_READ rd
#include "../reader/hero_membership.inc"
#undef HERO_READ

struct Selection { uintptr_t data, secondary; uint32_t packed, padding; };
static_assert(sizeof(Selection)==24);
struct Turn {
    uintptr_t client, manager, world, context, player;
    int owner;
};

static uintptr_t live_context() {
    uintptr_t service=ptr(base+0x1b61d00);
    uintptr_t expected=ptr(service+0x20),field;
    if(!service || !expected || !rd(expected,&field,sizeof(field))) return 0;
    using Context=uintptr_t (*)();
    return reinterpret_cast<Context>(base+0x878c00)()==expected ? expected : 0;
}

static int local_seat(uintptr_t world) {
    int high=word(world+0x2e0),low=word(world+0x2e4),found=-1;
    if(high==-1 || low==-1 || (!high && !low)) return -1;
    for(int i=0;i<2;i++) {
        uintptr_t identity=ptr(world+0x30+8*i);
        if(identity && word(identity)==high && word(identity+4)==low) {
            if(found!=-1) return -1;
            found=i;
        }
    }
    return found;
}

// Only read slots of the verified local player. Validate the equipped variant
// separately from the descriptor, whose secondary pointer is not always a spell.
static uintptr_t equipped(uintptr_t slot,int form) {
    uintptr_t data=ptr(slot+0x10),list=ptr(data+0x258),found=0;
    int count=word(data+0x264),cap=word(data+0x260);
    if(!list || count<1 || count>16 || count>cap || cap>32) return 0;
    for(int i=0;i<count;i++) {
        uintptr_t entry=ptr(list+8*i);
        int code=word(ptr(entry+0x2e0)+0x64);
        if(code<0) return 0;
        if(code==form) {
            if(found) return 0;
            found=entry;
        }
    }
    return found;
}

static Result select_card(const Turn &t,const Request &q,Selection &out) {
    uintptr_t p=t.player, hand=ptr(p+0x210), deck=ptr(t.world+0x88+8*t.owner);
    if(!hand || word(p+0x21c)!=4 || !deck || word(deck+0x2c)!=8) return BadHand;
    int index=word(hand+4*q.slot);
    if(index<0 || index>=8) return BadHand;
    uintptr_t slot=ptr(ptr(deck+0x20)+8*index), data=ptr(slot+0x10);
    if(!slot || !data || word(data+0x40)!=q.card ||
       (ptr(slot)!=base+0x1a27860 && ptr(slot)!=base+0x1a56fe8)) return BadHand;
    int flags=word(slot+0x1c);
    if(flags<0 || bool(flags&2)!=bool(q.hero) || bool(flags&1)!=(q.progress>=0)) return BadForm;
    if(q.hero && (!hero_spec(q.hero) || word(equipped(slot,2)+0x40)!=q.hero)) return BadForm;
    if(q.progress>=0) {
        int required=word(equipped(slot,1)+0x2bc);
        if(required<1 || required>16 || q.progress>required || word(p+0x2f4)!=8 ||
           word(ptr(p+0x2e8)+4*index)!=q.progress) return BadForm;
    }
    // AArch64 ABI returns this 24-byte descriptor through the indirect result register.
    using Build=Selection (*)(uintptr_t,uintptr_t,int);
    out=reinterpret_cast<Build>(base+0xf671a0)(slot,p,0);
    if(out.data!=data || int((out.packed>>22)&63)!=index+1) return BadHand;
    if(int(out.packed>>28)!=q.cost) return BadCost;
    return Checked;
}

static Result select_source(const Turn &t,const Request &q,uintptr_t &source) {
    const HeroSpec *spec=hero_spec(q.card);
    if(!spec || q.charges>spec->max_charges) return BadSource;
    uintptr_t objects=ptr(ptr(t.world+0xe0)+0x10),items=ptr(objects+8);
    int count=word(objects+0x14);
    if(!items || count<=0 || count>4096) return BadSource;
    for(int i=0;i<count;i++) {
        uintptr_t obj=ptr(items+8*i);
        uint32_t uid;
        if(!obj || !rd(obj+8,&uid,4)) return BadSource;
        if(uid!=q.source) continue;
        if(source || word(obj+0x78)!=t.owner || word(obj+0xac)!=q.card) return BadSource;
        source=obj;
    }
    uintptr_t data=ptr(source+0x48),hp=ptr(ptr(source+0x18)+16);
    if(!source || !data || !hero_source(q.card,(uint32_t)word(data+0x40)) ||
       !hp || ptr(hp+8)!=source || word(hp+0x10)<=0) return BadSource;
    uintptr_t ability=ptr(data+0x710),control=ptr(t.player+0x3a0+8*q.controller);
    int a,b;
    if(!ability || ptr(control)!=base+0x1a51c30 || ptr(control+0x20)!=t.player ||
       ptr(ptr(control+0x90)+0x710)!=ability || !rd(control+0x68,&a,4) ||
       !rd(source+0x98,&b,4) || a!=b ||
       (spec->require_membership && (word(ability+0xb0)!=spec->max_charges ||
        !hero_controller_contains(control,source)))) return BadController;
    if(word(ability+0xb4)!=q.cost) return BadCost;
    if(word(control+0x98)!=2 || word(control+0x80)!=q.charges || word(control+0x78)!=0)
        return NotReady;
    using CanUse=int (*)(uintptr_t,uintptr_t,uintptr_t);
    return reinterpret_cast<CanUse>(base+0x109b73c)(t.player,t.manager,source)==0 ? Checked : NotReady;
}

static Result handle_turn(const Turn &t,const Request &q,const BattleEpoch &epoch,bool armed) {
    Result result=epoch.check(q);
    if(result!=Checked) return result;
    if(t.owner!=q.owner || !t.player) return WrongSeat;
    if(!t.context || ptr(t.client+0x90)!=t.manager) return NoContext;
    if(q.op==Bind) return Bound;
    int elixir=word(t.player+0x2f8);
    if(elixir<q.cost*10000 || elixir>100000) return NoResource;
    uintptr_t source=0;
    Selection selection{};
    result=q.op==Card ? select_card(t,q,selection) : select_source(t,q,source);
    if(result!=Checked || !armed) return result;
    if(!still_connected()) return Expired;

    // Build only the two registered game commands. No local queue emulation.
    using Allocate=void *(*)(size_t);
    using InitCard=void (*)(void *,uintptr_t);
    using InitSkill=void (*)(void *,uintptr_t,uintptr_t);
    using Submit=int (*)(uintptr_t,void **,int);
    auto *command=static_cast<uint8_t *>(reinterpret_cast<Allocate>(base+0x198db50)(q.op==Card?0x58:0x38));
    if(!command) return AllocationFailed;
    if(q.op==Card) {
        reinterpret_cast<InitCard>(base+0xe55ea4)(command,t.context);
        using SetSelection=void (*)(void *,const Selection *);
        using SetTarget=void (*)(void *,int,int);
        reinterpret_cast<SetSelection>(base+0xe56684)(command,&selection);
        reinterpret_cast<SetTarget>(base+0xe5640c)(command,q.x,q.y);
    } else {
        reinterpret_cast<InitSkill>(base+0xe57d94)(command,t.context,source);
    }
    if(ptr((uintptr_t)command)!=base+(q.op==Card?0x1a29748:0x1a29bc8) ||
       ptr((uintptr_t)command+0x20)!=t.context ||
       (q.op==Card && (memcmp(command+0x38,&selection,20) ||
                        word((uintptr_t)command+0x28)!=q.x || word((uintptr_t)command+0x2c)!=q.y)) ||
       (q.op==Skill && (uint32_t)word((uintptr_t)command+0x28)!=q.source)) {
        reinterpret_cast<void (*)(void *)>(base+0x198db60)(command);
        return WrongCommand;
    }
    void *owned=command;
    int ok=reinterpret_cast<Submit>(base+0xd9c598)(t.client,&owned,1);
    return (ok&1) ? Submitted : ClientRejected;
}
