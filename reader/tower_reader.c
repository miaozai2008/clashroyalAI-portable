// Read-only external telemetry for one pinned Null's Royale 16.635.1 process.
// No ptrace, injected code, hooks, network, or writes to the game's address space.
#define _FILE_OFFSET_BITS 64
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#define MAX_OBJECTS 4096
#define MAX_RUNTIMES 8
static int memfd=-1,pid;
static uint64_t base;
static volatile sig_atomic_t running=1;
typedef struct { uint64_t pointer; uint32_t uid; int owner; } Object;
typedef struct { uint64_t manager,state,objects[MAX_OBJECTS]; int tick,count; } Battle;
typedef struct { uint64_t address,source,stat; uint32_t uid; int owner,kind; int32_t raw[8]; } Runtime;
static Runtime cached[MAX_RUNTIMES];
static int cached_count;
static void stop(int sig) { (void)sig; running=0; }
static int rd(uint64_t address,void *out,size_t size) {
    return address>=4096 && pread(memfd,out,size,(off_t)address)==(ssize_t)size;
}
static uint64_t ptr(uint64_t address) { uint64_t v=0; rd(address,&v,8); return v; }
static int32_t word(uint64_t address) { int32_t v=-1; rd(address,&v,4); return v; }
#include "clashmaster_result.inc"
static int find_base(void) {
    char path[64],line[1024]; snprintf(path,sizeof(path),"/proc/%d/maps",pid);
    FILE *f=fopen(path,"r"); if(!f) return 0;
    while(fgets(line,sizeof(line),f)) {
        uint64_t lo,hi,offset; char perm[5];
        if(sscanf(line,"%"SCNx64"-%"SCNx64" %4s %"SCNx64,&lo,&hi,perm,&offset)==4 &&
           offset==0 && strstr(line,"/lib/arm64/libg.so")) { base=lo; break; }
    }
    fclose(f); return base!=0;
}
static int attest(void) {
    // Fingerprints include recovered field loads, not only generic prologues.
    static const unsigned char dagger[]={0x68,0x0e,0x40,0xf9,0x08,0xed,0x40,0xb9,0x68,0x62,0x00,0xb9};
    static const unsigned char chef[]={0x68,0x0e,0x40,0xf9,0x08,0x85,0x41,0xb9,0x68,0x6a,0x00,0xb9};
    static const unsigned char hero_runtime[]={0x08,0x78,0x40,0xb9,0x1f,0x01,0x00,0x71,
        0x6d,0x00,0x00,0x54,0xa0,0x7d,0x80,0x52};
    static const unsigned char hero_cost[]={0x08,0x48,0x40,0xf9,0x88,0x00,0x00,0xb4,
        0x08,0x89,0x43,0xf9,0x00,0xb5,0x40,0xb9};
    static const unsigned char evolution_slot[]={0x00,0x1c,0x40,0xb9,0xe0,0x81,0xf5,0x17};
    static const unsigned char evolution_form[]={0x09,0x64,0x82,0xb9,0x69,0x01,0x00,0x34,0x08,0x2c,0x41,0xf9};
    static const unsigned char evolution_progress[]={0x89,0x76,0x41,0xf9,0x29,0x59,0x73,0xb8,0x1f,0x01,0x00,0x71};
    static const unsigned char build_id[]={0x17,0x9a,0xc4,0xbd,0x38,0xc2,0x05,0xbc,0x50,0x41,0xd3,0x72,0xa7,0x9f,0x1c,0x2f,0x92,0x9b,0x1c,0x30};
    unsigned char bytes[20];
    return rd(base+0x1c0d780,bytes,20) && !memcmp(bytes,build_id,20) &&
           rd(base+0x10a1284,bytes,12) && !memcmp(bytes,dagger,12) &&
           rd(base+0x10a538c,bytes,12) && !memcmp(bytes,chef,12) &&
           rd(base+0x10a47c0,bytes,16) && !memcmp(bytes,hero_runtime,16) &&
           rd(base+0x10a445c,bytes,16) && !memcmp(bytes,hero_cost,16) &&
           rd(base+0x1155cb0,bytes,sizeof(evolution_slot)) && !memcmp(bytes,evolution_slot,sizeof(evolution_slot)) &&
           rd(base+0xf640c0,bytes,sizeof(evolution_form)) && !memcmp(bytes,evolution_form,sizeof(evolution_form)) &&
           rd(base+0x109b640,bytes,sizeof(evolution_progress)) &&
           !memcmp(bytes,evolution_progress,sizeof(evolution_progress));
}
enum { PLAYER_MODE=4, OPENING_TICKS=90 };
static int local_seat(const Battle *b);
typedef enum { BATTLE_UNAVAILABLE, BATTLE_IDLE, BATTLE_VIEW, BATTLE_NO_SEAT, BATTLE_LATE,
               BATTLE_ACTIVE, BATTLE_FINALIZED } BattleStatus;
static BattleStatus battle(Battle *b) {
    memset(b,0,sizeof(*b));
    uint64_t singleton,ctrl;
    int32_t scene;
    if(!rd(base+0x1b7d210,&singleton,sizeof(singleton))) return BATTLE_UNAVAILABLE;
    if(!singleton) return BATTLE_IDLE;
    if(!rd(singleton+0x28,&ctrl,sizeof(ctrl))) return BATTLE_UNAVAILABLE;
    if(!ctrl) return BATTLE_IDLE;
    if(!rd(ctrl+0x30,&scene,sizeof(scene))) return BATTLE_UNAVAILABLE;
    if(scene!=9) return BATTLE_IDLE;
    // An own replay can have a matching local account. Check the session
    // before resolving either player's resources, hand or skill state.
    if(word(singleton+8)!=PLAYER_MODE) return BATTLE_VIEW;
    b->manager=ptr(ctrl+0x90); b->state=ptr(b->manager+0xa8);
    b->tick=word(b->manager+0x60);
    uint8_t over;
    if(b->tick<0 || !read_finalized(b->state,&over)) return BATTLE_UNAVAILABLE;
    if(over) return BATTLE_FINALIZED;
    if(local_seat(b)<0) return BATTLE_NO_SEAT;
    uint64_t om=ptr(ptr(b->state+0xe0)+0x10),vec=ptr(om+8);
    b->count=word(om+0x14);
    if(b->count<0 || b->count>MAX_OBJECTS ||
       !rd(vec,b->objects,(size_t)b->count*8)) return BATTLE_UNAVAILABLE;
    return BATTLE_ACTIVE;
}
static int object(const Battle *b,uint64_t address,Object *o) {
    int found=0; for(int i=0;i<b->count;i++) if(b->objects[i]==address) { found=1; break; }
    if(!found || !rd(address+8,&o->uid,4)) return 0;
    o->pointer=address; o->owner=word(address+0x78);
    return o->uid>0 && o->owner>=0 && o->owner<2;
}
static int local_seat(const Battle *b) {
    // Same local-account comparison as RoyaleBot::local_owner. Only the matched
    // side's elixir is read; no opponent hand, resources, or identity is emitted.
    int32_t high=word(b->state+0x2e0),low=word(b->state+0x2e4);
    if((high==0 && low==0) || high==-1 || low==-1) return -1;
    int found=-1;
    for(int i=0;i<2;i++) {
        uint64_t identity=ptr(b->state+0x30+(uint64_t)i*8);
        if(identity && word(identity)==high && word(identity+4)==low) {
            if(found!=-1) return -1;
            found=i;
        }
    }
    return found;
}
static int own_elixir(const Battle *b,int *owner,int32_t *value) {
    int found=local_seat(b);
    if(found<0) return 0;
    uint64_t player=ptr(b->state+0xe0+(uint64_t)found*8);
    int32_t a,c;
    // Pinned 16.635.1 LogicPlayer resource field; 10000 raw = one elixir.
    if(!player || !rd(player+0x2f8,&a,4) || !rd(player+0x2f8,&c,4) ||
       a!=c || a<0 || a>100000) return 0;
    *owner=found;*value=a;return 1;
}
static int runtime(const Battle *b,uint64_t address,Runtime *out) {
    uint64_t vt=ptr(address),stat=ptr(address+0x18),source=ptr(address+0x20);
    int kind=(vt==base+0x1a51810)?1:((vt==base+0x1a51ec0)?2:0);
    Object o; if(!kind || !object(b,source,&o)) return 0;
    if(ptr(stat)!=(base+(kind==1?0x1a3f6a8:0x1a40168))) return 0;
    Runtime r; memset(&r,0,sizeof(r)); r.address=address; r.source=source; r.stat=stat;
    r.uid=o.uid; r.owner=o.owner; r.kind=kind;
    if(kind==1) {
        r.raw[0]=word(address+0x60); r.raw[1]=word(address+0x64);
        r.raw[2]=word(stat+0xec); r.raw[3]=word(stat+0xf0); r.raw[4]=word(stat+0xf4);
        if(r.raw[2]!=8 || r.raw[3]<=0 || r.raw[3]>10000 || r.raw[4]!=1 ||
           r.raw[0]<0 || r.raw[0]>r.raw[2] || r.raw[1]<0 || r.raw[1]>r.raw[3]) return 0;
    } else {
        r.raw[0]=word(address+0x68); r.raw[1]=word(address+0x6c);
        int32_t contribution_base=word(stat+0xec);
        if(contribution_base<=0 || contribution_base>500000) return 0;
        r.raw[2]=word(address+0x74); r.raw[3]=contribution_base*20;
        r.raw[4]=word(stat+0x184);
        uint64_t target=ptr(address+0x78); Object t;
        if(target && r.raw[2]!=-1 && r.raw[2]!=-50) {
            // A recipient can die during the windup; it is then absent from
            // the current object set. Never publish its stale handle as alive.
            if(object(b,target,&t)) {
                if(t.owner!=o.owner) return 0;
                r.raw[5]=(int32_t)t.uid;
            }
        }
        if(r.raw[3]<=0 || r.raw[3]>10000000 || r.raw[4]<=0 || r.raw[4]>60000 ||
           r.raw[0]<0 || r.raw[0]>r.raw[4] || r.raw[1]<0 ||
           (r.raw[2]<0 && r.raw[2]!=-1 && r.raw[2]!=-50)) return 0;
    }
    memcpy(out,&r,sizeof(r)); return 1;
}
static uint64_t scan(const Battle *b) {
    cached_count=0;
    // Live-verified LogicActionComponent: object+0x28, vector at +0x50,
    // capacity +0x58, length +0x5c. Only the fixed six arena towers qualify.
    for(int i=0;i<b->count;i++) {
        Object o; if(!object(b,b->objects[i],&o) || o.uid<5000000 || o.uid>5000005) continue;
        uint64_t component=ptr(o.pointer+0x28);
        if(ptr(component)!=base+0x1a4f980 || ptr(component+8)!=o.pointer) continue;
        uint64_t vec=ptr(component+0x50);
        int count=word(component+0x5c),capacity=word(component+0x58);
        if(count<0 || count>32 || capacity<count || capacity>128) continue;
        for(int j=0;j<count;j++) {
            Runtime r;
            if(runtime(b,ptr(vec+(uint64_t)j*8),&r) && r.source==o.pointer && cached_count<MAX_RUNTIMES)
                cached[cached_count++]=r;
        }
    }
    return 0;
}
static uint64_t now_ns(void) {
    struct timespec t; clock_gettime(CLOCK_MONOTONIC,&t);
    return (uint64_t)t.tv_sec*1000000000ULL+(uint64_t)t.tv_nsec;
}
#include "public_motion.inc"
#include "fast_state.inc"
int main(int argc,char **argv) {
    if(argc<2) return 2;
    pid=atoi(argv[1]); if(pid<2) return 2;
    int seconds=0,full_state=0,modes_only=0;
    for(int i=2;i<argc;i++) {
        if(!strcmp(argv[i],"--full-state")) full_state=1;
        else if(!strcmp(argv[i],"--modes-only")) modes_only=1;
        else seconds=atoi(argv[i]);
    }
    char path[64],cmd[64]={0}; snprintf(path,sizeof(path),"/proc/%d/cmdline",pid);
    int fd=open(path,O_RDONLY|O_CLOEXEC); if(fd<0) return 3;
    ssize_t n=read(fd,cmd,sizeof(cmd)-1); close(fd);
    if(n<=0 || strcmp(cmd,"nullsroyale.rel.free")) return 4;
    snprintf(path,sizeof(path),"/proc/%d/mem",pid);
    memfd=open(path,O_RDONLY|O_CLOEXEC); if(memfd<0 || !find_base() || !attest()) {
        fprintf(stderr,"target memory/build validation failed: %s\n",strerror(errno)); return 5;
    }
    if(full_state && (!public_layout_attested() || !public_timing_attested())) {
        fprintf(stderr,"public entity component validation failed\n"); return 5;
    }
    signal(SIGTERM,stop); signal(SIGINT,stop); signal(SIGHUP,stop);
    setvbuf(stdout,NULL,_IOLBF,0);
    printf("{\"kind\":\"tower_reader_ready\",\"schema\":\"firstlight-towers/1\","
           "\"terminal_schema\":\"" TERMINAL_SCHEMA "\",\"pid\":%d,\"reader_pid\":%d}\n",pid,getpid());
    uint64_t began=now_ns(),generation=0,last_scan=0,previous_state=0,sequence=0;
    int previous_tick=-1,last_full_tick=-100,terminal_sent=0;
    BattleStatus viewing=BATTLE_IDLE;
    while(running && (!seconds || now_ns()-began<(uint64_t)seconds*1000000000ULL)) {
        if(modes_only) {
            uint64_t root=ptr(base+0x1b7d210),client=ptr(root+0x28);
            int mode=word(root+8),scene=word(client+0x30);
            int tick=scene==9 ? word(ptr(client+0x90)+0x60) : -1;
            if(mode!=previous_tick || scene!=last_full_tick) {
                printf("{\"kind\":\"view_mode\",\"mode\":%d,\"scene\":%d,\"tick\":%d}\n",mode,scene,tick);
                previous_tick=mode; last_full_tick=scene;
            }
            usleep(50000);
            continue;
        }
        Battle before,after; uint64_t scanned=0;
        BattleStatus status=battle(&before);
        // A spectator may also be in online mode. Only start tracking a
        // player after witnessing the opening, never from a mid-game join.
        if(status==BATTLE_ACTIVE && (before.manager!=generation || before.state!=previous_state)
           && before.tick>=OPENING_TICKS) status=BATTLE_LATE;
        if(status==BATTLE_UNAVAILABLE) {
            if(kill(pid,0)!=0 && errno==ESRCH) break;
            usleep(10000); continue;
        }
        if(status==BATTLE_VIEW || status==BATTLE_NO_SEAT || status==BATTLE_LATE) {
            if(viewing!=status) {
                const char *reason=status==BATTLE_VIEW?"mode":status==BATTLE_NO_SEAT?"no_local_seat":"late_join";
                printf("{\"kind\":\"view_mode\",\"active\":false,\"mode\":%d,\"reason\":\"%s\","
                       "\"tick\":%d,\"generation\":%"PRIu64"}\n",
                       word(ptr(base+0x1b7d210)+8),reason,status==BATTLE_VIEW?-1:before.tick,sequence);
            }
            viewing=status; generation=0; cached_count=0; previous_tick=-1;
            last_full_tick=-100; prior_position_tick=-1;
            usleep(50000); continue;
        }
        viewing=BATTLE_IDLE;
        if(status==BATTLE_FINALIZED) {
            if(generation==before.manager && previous_state==before.state &&
               before.tick>=previous_tick && !terminal_sent &&
               battle(&after)==BATTLE_FINALIZED && after.manager==before.manager &&
               after.state==before.state && after.tick==before.tick)
                terminal_sent=print_terminal(&after,sequence);
            usleep(10000); continue;
        }
        if(status==BATTLE_IDLE) {
            if(generation && battle(&after)!=BATTLE_IDLE) {usleep(10000);continue;}
            if(generation)
                printf("{\"kind\":\"tower_runtime\",\"active\":false,\"generation\":%"PRIu64",\"states\":[]}\n",sequence);
            generation=0; cached_count=0; previous_tick=-1;last_full_tick=-100;prior_position_tick=-1;
            usleep(100000); continue;
        }
        int reset=before.manager!=generation || before.state!=previous_state || before.tick<previous_tick;
        if(reset) retired_count=0;
        if(terminal_sent && !reset) {usleep(10000);continue;}
        // Poll the game clock more often than one game tick. Publish only
        // on advancement, or when retrying a rejected full capture.
        if(full_state && !reset && before.tick==previous_tick && before.tick-last_full_tick<5) {
            usleep(10000);continue;
        }
        if(reset || (!cached_count && now_ns()-last_scan>2000000000ULL)) {
            scanned=scan(&before); last_scan=now_ns();
        }
        Runtime current[MAX_RUNTIMES]; int count=0;
        for(int i=0;i<cached_count;i++) {
            Runtime a,c;
            if(runtime(&before,cached[i].address,&a) && runtime(&before,cached[i].address,&c) &&
               a.uid==cached[i].uid && a.stat==cached[i].stat && !memcmp(&a,&c,sizeof(a))) current[count++]=a;
        }
        int own_owner=-1;int32_t elixir_raw=-1;
        int have_elixir=own_elixir(&before,&own_owner,&elixir_raw);
        int want_full=full_state && (reset || before.tick-last_full_tick>=5);
        int want_positions=full_state && !reset && !want_full && before.tick-last_full_tick==4;
        uint64_t full_started_ns=want_full?now_ns():0;
        fast_error="snapshot_changed";
        int have_full=want_full && fast_snapshot(&before,&fast_a) && fast_snapshot(&before,&fast_b) &&
                      !memcmp(&fast_a,&fast_b,sizeof(fast_a));
        if(want_positions) capture_public_positions(&before);
        if(battle(&after)!=BATTLE_ACTIVE || before.manager!=after.manager || before.state!=after.state || before.tick!=after.tick ||
           ((have_full || want_positions) && (before.count!=after.count ||
            memcmp(before.objects,after.objects,(size_t)before.count*8)))) {
            if(want_positions) prior_position_tick=-1;
            usleep(10000);continue;
        }
        if(reset) {
            ++sequence; generation=after.manager; previous_state=after.state;
            terminal_sent=0;last_full_tick=-100;prior_position_tick=-1;
        }
        previous_tick=after.tick;
        uint64_t sampled_ns=now_ns();
        printf("{\"kind\":\"tower_runtime\",\"active\":true,\"tick\":%d,\"battle\":\"%"PRIx64"\","
               "\"mode\":4,\"generation\":%"PRIu64",\"sample_ns\":%"PRIu64",\"scan_bytes\":%"PRIu64",\"states\":[",
               after.tick,generation,sequence,sampled_ns,scanned);
        for(int i=0;i<count;i++) {
            Runtime *r=&current[i];
            printf("%s{\"uid\":%u,\"owner\":%d,\"kind\":\"%s\",",i?",":"",r->uid,r->owner,r->kind==1?"dagger":"chef");
            if(r->kind==1) printf("\"charge_count\":%d,\"max_charge_count\":%d,\"recharge_elapsed_ms\":%d,\"recharge_duration_ms\":%d",r->raw[0],r->raw[2],r->raw[1],r->raw[3]);
            else printf("\"start_delay_remaining_ms\":%d,\"cooking_contribution\":%d,\"throw_delay_remaining_ms\":%d,\"contribution_needed\":%d,\"start_delay_duration_ms\":%d,\"target_uid\":%d",r->raw[0],r->raw[1],r->raw[2],r->raw[3],r->raw[4],r->raw[5]);
            putchar('}');
        }
        printf("]");
        if(have_elixir) printf(",\"own_elixir\":{\"owner\":%d,\"raw\":%d}",own_owner,elixir_raw);
        if(want_full) printf(",\"full_capture_ns\":%"PRIu64,sampled_ns-full_started_ns);
        if(have_full) {
            retired_owner=fast_a.owner;
            retired_count=fast_a.non_carrier_count;
            memcpy(retired,fast_a.non_carriers,(size_t)retired_count*sizeof(*retired));
            print_fast_state(&fast_a,after.tick,generation);last_full_tick=after.tick;
        }
        else if(want_full) printf(",\"full_state_error\":\"%s\"",fast_error);
        puts("}");
        usleep(full_state?10000:50000);
    }
    close(memfd); return 0;
}
