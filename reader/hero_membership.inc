// Exact 16.635.1 ChampionController carrier vector at +0xa0.
// HERO_READ is the reader's local or external bounded memory accessor.
static int hero_controller_contains(uintptr_t controller,uintptr_t source) {
    uintptr_t vector=0,items=0;
    int count=0,capacity=0,matches=0;
    if(!HERO_READ(controller+0xa0,&vector,8) || !vector ||
       !HERO_READ(vector,&items,8) || !items ||
       !HERO_READ(vector+8,&capacity,4) || !HERO_READ(vector+12,&count,4) ||
       count<1 || count>capacity || capacity>256) return 0;
    for(int i=0;i<count;i++) {
        uintptr_t member=0;
        if(!HERO_READ(items+(uintptr_t)i*8,&member,8) || !member) return 0;
        if(member==source) matches++;
    }
    return matches==1;
}
