// Public LogicCharacter timing, ported from ClashMaster phase_runtime_layout.h.
// Copyright (c) 2026 Raj Kashyap. MIT license: docs/ClashMaster-LICENSE.txt.
// The fixed 16.635.1 tick routine subtracts the scaled step from +0x15c.
// Coordinates are observed on adjacent ticks, without calling engine code.
#define PUBLIC_CHARACTER_VTABLE 0x1a4fbb8
#define MAX_STEP_DISTANCE 1000

typedef struct { uint64_t address; uint32_t uid; int32_t x,y; } PublicPosition;
static PublicPosition prior_positions[MAX_OBJECTS];
static int prior_position_count,prior_position_tick=-1;
static uint64_t prior_position_battle,prior_position_state;

static int public_timing_attested(void) {
    static const uint8_t decrement[]={0x69,0x5e,0x41,0xb9,0x68,0x1e,0x41,0xb9,
        0x29,0x01,0x00,0x6b,0x29,0x7d,0xa9,0x0a,0x69,0x5e,0x01,0xb9};
    uint8_t actual[sizeof(decrement)];
    return rd(base+0x1077538,actual,sizeof(actual)) && !memcmp(actual,decrement,sizeof(actual));
}

static int compare_position_uid(const void *left,const void *right) {
    uint32_t a=((const PublicPosition *)left)->uid,b=((const PublicPosition *)right)->uid;
    return (a>b)-(a<b);
}

static void capture_public_positions(const Battle *battle) {
    prior_position_count=0;
    for(int i=0;i<battle->count;i++) {
        uint64_t object=battle->objects[i];
        if(ptr(object)!=base+PUBLIC_CHARACTER_VTABLE) continue;
        int32_t xy[2],again[2];
        uint32_t uid;
        if(!rd(object+8,&uid,4) || !uid || !rd(object+0x7c,xy,sizeof(xy)) ||
           !rd(object+0x7c,again,sizeof(again)) || memcmp(xy,again,sizeof(xy)) ||
           xy[0]<-5000 || xy[0]>23000 || xy[1]<-5000 || xy[1]>37000) continue;
        prior_positions[prior_position_count++]=(PublicPosition){object,uid,xy[0],xy[1]};
    }
    qsort(prior_positions,(size_t)prior_position_count,sizeof(prior_positions[0]),compare_position_uid);
    prior_position_tick=battle->tick;
    prior_position_battle=battle->manager;
    prior_position_state=battle->state;
}

static int read_public_velocity(const Battle *battle,uint64_t address,uint32_t uid,
                                int32_t x,int32_t y,int32_t *vx,int32_t *vy) {
    if(prior_position_tick!=battle->tick-1 || prior_position_battle!=battle->manager ||
       prior_position_state!=battle->state) return 0;
    PublicPosition key={.uid=uid};
    const PublicPosition *previous=bsearch(&key,prior_positions,(size_t)prior_position_count,
                                          sizeof(prior_positions[0]),compare_position_uid);
    if(!previous || previous->address!=address) return 0;
    int32_t dx=x-previous->x,dy=y-previous->y;
    if(abs(dx)>MAX_STEP_DISTANCE || abs(dy)>MAX_STEP_DISTANCE ||
       dx*dx+dy*dy>MAX_STEP_DISTANCE*MAX_STEP_DISTANCE) return 0;
    *vx=dx;*vy=dy;
    return 1;
}
