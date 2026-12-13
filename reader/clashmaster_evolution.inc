// Progress vector adapted from ClashMaster (MIT, docs/ClashMaster-LICENSE.txt),
// cr_replay_probe.cpp::read_native_player_runtime. Use the pinned ARM64
// engine's card-selection layout for equipment flags and form data.
typedef struct {
    int32_t progress, required;
    char form[96];
} FastEvolution;

static int deck_slot_flags(uint64_t slot, int32_t card) {
    uint64_t vt=ptr(slot),data=ptr(slot+0x10);
    if((vt!=base+0x1a27860 && vt!=base+0x1a56fe8) || word(data+0x40)!=card)
        return -1;
    return word(slot+0x1c);
}

// The engine's variant lookup (libg+0xf640b8): 1 is evolution, 2 is hero.
static uint64_t deck_form_data(uint64_t slot, int wanted) {
    uint64_t data=ptr(slot+0x10),variants[16],form=0;
    int count=word(data+0x264),capacity=word(data+0x260);
    if(count<1 || count>16 || capacity<count || capacity>32 ||
       !rd(ptr(data+0x258),variants,(size_t)count*sizeof(variants[0]))) return 0;
    for(int i=0;i<count;i++) {
        int code=word(ptr(variants[i]+0x2e0)+0x64);
        if(code<0) return 0;
        if(code!=wanted) continue;
        if(form) return 0;
        form=variants[i];
    }
    return form;
}

static int read_own_evolutions(uint64_t player, uint64_t slots, const int32_t *deck_ids,
                               FastEvolution *evolutions) {
    int32_t progress[8];
    int capacity=word(player+0x2f0);
    if(word(player+0x2f4)!=8 || capacity<8 || capacity>32 ||
       !rd(ptr(player+0x2e8),progress,sizeof(progress))) return 0;
    for(int i=0;i<8;i++) {
        uint64_t slot=ptr(slots+(uint64_t)i*8);
        int flags=deck_slot_flags(slot,deck_ids[i]);
        if(flags<0) return 0;
        if(!(flags&1)) {
            if(progress[i]!=0) return 0;
            continue;
        }
        uint64_t form=deck_form_data(slot,1);
        int required=word(form+0x2bc);
        if(required<1 || required>16 || progress[i]<0 || progress[i]>required ||
           !native_string(form+0x28,evolutions[i].form,sizeof(evolutions[i].form))) return 0;
        evolutions[i].progress=progress[i];
        evolutions[i].required=required;
    }
    return 1;
}
