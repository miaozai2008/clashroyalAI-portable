// Local-only Null's training extension. All integers are little endian.
#pragma once
#include <stdint.h>

enum Operation { Bind=0, Card=153, Skill=189 };
enum Result {
    Submitted=0, Checked=1, Bound=2, BadPacket=3, WrongBattle=4, BadClock=5,
    WrongSeat=6, NoContext=7, BadHand=8, BadForm=9, BadCost=10, NoResource=11,
    BadSource=12, BadController=13, NotReady=14, AllocationFailed=15,
    WrongCommand=16, ClientRejected=17, Expired=18, WrongGeneration=19
};
struct Request {
    uint64_t session, id, battle;  // battle is only compared, never dereferenced
    int32_t op, tick, owner, card, cost, slot, x, y, hero, progress;
    uint32_t source;
    int32_t controller, charges, generation;
};
struct Reply { Request echo; int32_t result, tick, generation, reserved; };
static_assert(sizeof(Request)==80 && sizeof(Reply)==96);

static bool valid_request(const Request &q) {
    if(!q.session || !q.id || !q.battle || q.tick<0 || (q.owner!=0 && q.owner!=1)) return false;
    if(q.op==Bind) return !q.generation && !q.card && !q.cost && !q.slot && !q.x && !q.y &&
        !q.hero && !q.progress && !q.source && !q.controller && !q.charges;
    if(q.generation<=0 || q.card<=0 || q.cost<0 || q.cost>10 || q.tick<90) return false;
    if(q.op==Card) return q.slot>=0 && q.slot<4 && q.x>=0 && q.x<18000 && q.y>=0 && q.y<32000 &&
        q.hero>=0 && q.progress>=-1 && q.progress<=16 && (!q.hero || q.progress==-1) &&
        !q.source && !q.controller && !q.charges && q.card!=28000006;
    return q.op==Skill && q.source && q.controller>=0 && q.controller<2 &&
        q.charges>=1 && q.charges<=2 && !q.slot && !q.x && !q.y && !q.hero && !q.progress;
}

struct BattleEpoch {
    uint64_t manager=0, world=0;
    int32_t tick=-1, generation=0;
    void observe(uint64_t m,uint64_t w,int32_t t) {
        if(manager!=m || world!=w || t<tick) generation=generation==INT32_MAX?1:generation+1;
        manager=m; world=w; tick=t;
    }
    Result check(const Request &q) const {
        if(!valid_request(q)) return BadPacket;
        if(!world || manager!=q.battle) return WrongBattle;
        if(q.op!=Bind && q.generation!=generation) return WrongGeneration;
        if(tick<q.tick || tick-q.tick>14) return BadClock;
        return Checked;
    }
};
