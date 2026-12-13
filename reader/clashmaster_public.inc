// Adapted from ClashMaster cr_replay_probe.cpp (read_shield and
// read_native_type_three_state), commit 22dbca03d429b0e4ed04de213d2207b1108d171f.
// Copyright (c) 2026 Raj Kashyap. MIT license: docs/ClashMaster-LICENSE.txt.
// Use fixed ARM64 layout evidence with external pread; no engine calls.
#define MAX_EFFECTS_PER_OBJECT 64
#define MAX_PUBLIC_EFFECTS 1024

typedef struct {
    uint32_t id;
    int32_t remaining_ms;
} PublicEffect;

static int public_layout_attested(void) {
    const unsigned char type_two[]={0x40,0x00,0x80,0x52,0xc0,0x03,0x5f,0xd6};
    const unsigned char type_three[]={0x60,0x00,0x80,0x52,0xc0,0x03,0x5f,0xd6};
    const unsigned char proj_kind[]={0x80,0x00,0x80,0x52,0xc0,0x03,0x5f,0xd6};
    const unsigned char shield_init[]={0x60,0x2e,0x00,0xb9,0x60,0x32,0x00,0xb9};
    const unsigned char buff_getter[]={0x80,0xa1,0xff,0xb0,0x00,0x24,0x39,0x91,
        0xc0,0x03,0x5f,0xd6};
    unsigned char bytes[12];
    return rd(base+0x10c0ddc,bytes,8) && !memcmp(bytes,type_two,8) &&
        rd(base+0x10c0470,bytes,8) && !memcmp(bytes,shield_init,8) &&
        rd(base+0x10b79c4,bytes,8) && !memcmp(bytes,type_three,8) &&
        rd(base+0x108530c,bytes,8) && !memcmp(bytes,proj_kind,8) &&
        rd(base+0xebf530,bytes,12) && !memcmp(bytes,buff_getter,12) &&
        ptr(base+0x1a559a0+0x20)==base+0x10c0ddc &&
        ptr(base+0x1a55838+0x20)==base+0x10b79c4 &&
        ptr(base+0x1a50348+0x10)==base+0x108530c &&
        ptr(base+0x1a349f0+0x70)==base+0xebf530;
}

// Pinned 16.635.1 LogicProjectile layout (vtable libg+0x1a50348, kind getter
// libg+0x108530c): destination x/y at +0x120/+0x124, terminal byte at +0x170.
static int read_public_projectile(uint64_t object_address,int32_t *dest_x,
                                  int32_t *dest_y,int32_t *terminal) {
    int32_t dest[2];
    uint8_t term=0;
    if(ptr(object_address)!=base+0x1a50348 ||
       !rd(object_address+0x120,dest,sizeof(dest)) ||
       !rd(object_address+0x170,&term,1) ||
       term>1 || dest[0]< -5000 || dest[0]>23000 || dest[1]< -5000 || dest[1]>37000)
        return 0;
    *dest_x=dest[0];
    *dest_y=dest[1];
    *terminal=(int32_t)term;
    return 1;
}

// Slot 2 ownership was checked by the caller. 16.635.1 uses +0x2c/+0x30.
static void read_public_shield(uint64_t hp,int32_t *current,int32_t *maximum) {
    int32_t pair[2];
    if(ptr(hp)!=base+0x1a559a0 || !rd(hp+0x2c,pair,sizeof(pair)) ||
       pair[0]<0 || pair[1]<pair[0] || pair[1]>10000000) return;
    *current=pair[0];
    *maximum=pair[1];
}

static int read_public_effects(uint64_t component,uint64_t owner,int32_t *invisible,
                               PublicEffect *out,int remaining_capacity) {
    uint64_t identity[2],entries[MAX_EFFECTS_PER_OBJECT];
    struct { uint64_t entries; int32_t capacity,count; } vector;
    int32_t hidden;
    if(!rd(component,identity,sizeof(identity)) || identity[0]!=base+0x1a55838 ||
       identity[1]!=owner || !rd(component+0x18,&vector,sizeof(vector)) ||
       !rd(component+0x34,&hidden,sizeof(hidden)) || vector.count<0 ||
       vector.capacity<vector.count || vector.capacity>MAX_EFFECTS_PER_OBJECT ||
       hidden<0 || hidden>vector.count) return -1;
    *invisible=hidden;
    if(vector.count>remaining_capacity ||
       (vector.count && !rd(vector.entries,entries,(size_t)vector.count*sizeof(entries[0])))) return -1;

    PublicEffect effects[MAX_EFFECTS_PER_OBJECT];
    for(int i=0;i<vector.count;i++) {
        uint64_t entry=entries[i],asset=ptr(entry+0x18);
        if(ptr(asset)!=base+0x1a349f0 || !rd(asset+0x40,&effects[i].id,4) || !effects[i].id ||
           !rd(entry+0x08,&effects[i].remaining_ms,4) || effects[i].remaining_ms< -1) return -1;
    }
    memcpy(out,effects,(size_t)vector.count*sizeof(effects[0]));
    return vector.count;
}
