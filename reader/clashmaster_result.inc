// Adapted from ClashMaster cr_replay_probe.cpp::read_battle_result,
// commit 22dbca03d429b0e4ed04de213d2207b1108d171f.
// Copyright (c) 2026 Raj Kashyap. MIT license: docs/ClashMaster-LICENSE.txt.
#define TERMINAL_SCHEMA "firstlight-terminal/1"

static int read_finalized(uint64_t world,uint8_t *finalized) {
    return world && rd(world+0x1e0,finalized,sizeof(*finalized)) && *finalized<=1;
}

static int print_terminal(const Battle *b,uint64_t sequence) {
    int32_t first,second;
    uint8_t finalized;
    if(!rd(b->state+0x1b8,&first,sizeof(first)) ||
       !rd(b->state+0x1b8,&second,sizeof(second)) || first!=second ||
       !read_finalized(b->state,&finalized) || !finalized) return 0;
    printf("{\"kind\":\"battle_terminal\",\"schema\":\"" TERMINAL_SCHEMA "\",\"generation\":%"PRIu64
           ",\"tick\":%d,\"world_result_raw\":%d,\"winner\":",sequence,b->tick,first);
    if(first==0 || first==1) printf("%d",first);
    else printf("null");
    puts("}");
    return 1;
}
