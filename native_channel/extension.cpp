// Embedded extension for the single user-provided 16.635.1 training APK.
// No TCP listener, external process access, or caller-supplied addresses.
#include <android/log.h>
#include <jni.h>
#include <cstdint>
#include <cstring>
#include <cstdio>
#include <cerrno>
#include <fcntl.h>
#include <pthread.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/mman.h>
#include <unistd.h>
#include <time.h>
#include "protocol.h"
namespace {
#define LOGE(...) __android_log_print(ANDROID_LOG_ERROR,"LocalPlay",__VA_ARGS__)
#define LOGI(...) __android_log_print(ANDROID_LOG_INFO,"LocalPlay",__VA_ARGS__)
#include "game_step.inc"

static pthread_mutex_t lock=PTHREAD_MUTEX_INITIALIZER;
static int peer=-1;
static bool pending,done,armed,watching;
static Reply reply;
static int64_t deadline;

static int64_t now_ms() {
    timespec ts{};
    clock_gettime(CLOCK_MONOTONIC,&ts);
    return ts.tv_sec*1000+ts.tv_nsec/1000000;
}
static bool still_connected() {
    pollfd fd{peer,POLLIN,0};
    return peer>=0 && now_ms()<deadline && poll(&fd,1,0)==0;
}
#include "actions.inc"
#include "identity.inc"

static BattleEpoch epoch;
using Update=void (*)(uintptr_t,float);
static Update original_full,original_alt;
static int stage=0;
static void on_update(uintptr_t controller) {
    if(!controller || !__atomic_load_n(&watching,__ATOMIC_ACQUIRE)) return;
    if(pthread_mutex_trylock(&lock)!=0) return;
    struct Unlock { ~Unlock() { pthread_mutex_unlock(&lock); } } release;
    stage=1;
    uintptr_t root=ptr(base+0x1b7d210),client=ptr(root+0x28);
    if(!client || client!=controller) return;
    stage=2;
    uintptr_t manager=ptr(client+0x90);
    if(word(client+0x30)!=9 || !manager) return;
    stage=3;
    uintptr_t world=ptr(manager+0xa8);
    uint8_t ended;
    int tick=word(manager+0x60);
    if(!world || tick<0 || !rd(world+0x1e0,&ended,1) || ended) return;
    stage=4;
    epoch.observe(manager,world,tick);
    if(pending) {
        pending=false;
        int owner=local_seat(world);
        Turn turn{client,manager,world,live_context(),
                  owner<0 ? 0 : ptr(world+0xe0+8*owner),owner};
        reply.tick=tick;
        reply.generation=epoch.generation;
        reply.result=still_connected() ? handle_turn(turn,reply.echo,epoch,armed) : Expired;
        done=true;
    }
}
static void training_full(uintptr_t client,float delta) {
    original_full(client,delta);
    on_update(client);
}
static void training_alt(uintptr_t client,float delta) {
    original_alt(client,delta);
    on_update(client);
}

struct Hello { char version[8]; uint64_t session; };
struct Capabilities {
    Hello hello;
    char engine[64], registry[64];
    int32_t pid, cards;
};
static_assert(sizeof(Capabilities)==152);
static bool receive_all(int fd,void *storage,size_t bytes) {
    auto *p=static_cast<uint8_t *>(storage);
    while(bytes) {
        ssize_t n=recv(fd,p,bytes,0);
        if(n<=0) return false;
        bytes-=n;
        p+=n;
    }
    return true;
}
static void serve(int fd) {
    ucred cred{};
    socklen_t len=sizeof(cred);
    if(getsockopt(fd,SOL_SOCKET,SO_PEERCRED,&cred,&len) || (cred.uid!=0 && cred.uid!=2000)) return;
    timeval timeout{5,0};
    setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof(timeout));
    setsockopt(fd,SOL_SOCKET,SO_SNDTIMEO,&timeout,sizeof(timeout));
    Capabilities caps{};
    if(!receive_all(fd,&caps.hello,sizeof(Hello)) || !caps.hello.session) return;
    bool execute=!memcmp(caps.hello.version,"CRACT001",8);
    if(!execute && memcmp(caps.hello.version,"CRCHK001",8)) return;
    memcpy(caps.engine,ENGINE_SHA,64);
    memcpy(caps.registry,HERO_REGISTRY_SHA256,64);
    caps.pid=getpid();
    caps.cards=HERO_COUNT;
    if(send(fd,&caps,sizeof(caps),MSG_NOSIGNAL)!=sizeof(caps)) return;
    timeout.tv_sec=600;
    setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof(timeout));
    __atomic_store_n(&watching,true,__ATOMIC_RELEASE);
    uint64_t last=0;
    Request q;
    while(receive_all(fd,&q,sizeof(q))) {
        if(q.session!=caps.hello.session || q.id<=last || !valid_request(q)) break;
        last=q.id;
        pthread_mutex_lock(&lock);
        peer=fd; armed=execute; done=false;
        reply={q,Expired,-1,0,0};
        deadline=now_ms()+500;
        stage=0;
        pending=true;
        pthread_mutex_unlock(&lock);
        Reply out;
        for(;;) {
            usleep(3000);
            pthread_mutex_lock(&lock);
            bool complete=done || !still_connected();
            if(complete) {
                pending=false;
                out=reply;
                if(!done) LOGE("update expired stage=%d",stage);
                peer=-1;
            }
            pthread_mutex_unlock(&lock);
            if(complete) break;
        }
        if(send(fd,&out,sizeof(out),MSG_NOSIGNAL)!=sizeof(out)) break;
    }
    __atomic_store_n(&watching,false,__ATOMIC_RELEASE);
}

static void *listen_local(void *) {
    int server=socket(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC,0);
    if(server<0) return nullptr;
    sockaddr_un addr{};
    addr.sun_family=AF_UNIX;
    constexpr char name[]="nulls.training.cract1";
    memcpy(addr.sun_path+1,name,sizeof(name)-1);
    if(bind(server,reinterpret_cast<sockaddr *>(&addr),offsetof(sockaddr_un,sun_path)+sizeof(name)) ||
       listen(server,1)) {
        LOGE("local channel unavailable");
        close(server);
        return nullptr;
    }
    LOGI("native action channel ready");
    for(;;) {
        int fd=accept4(server,nullptr,nullptr,SOCK_CLOEXEC);
        if(fd<0) break;
        serve(fd);
        close(fd);
    }
    close(server);
    return nullptr;
}

static uintptr_t engine_address() {
    FILE *maps=fopen("/proc/self/maps","r");
    if(!maps) return 0;
    char line[1024],permissions[5]; unsigned long start=0,end,offset;
    while(fgets(line,sizeof(line),maps)) {
        if(strstr(line,"/lib/arm64/libg.so") &&
           sscanf(line,"%lx-%lx %4s %lx",&start,&end,permissions,&offset)==4 && !offset) break;
        start=0;
    }
    fclose(maps);
    return start;
}
static bool start() {
    char package[64]={};
    int fd=open("/proc/self/cmdline",O_RDONLY|O_CLOEXEC);
    if(fd<0) {LOGE("application identity unavailable");return false;}
    ssize_t n=read(fd,package,sizeof(package)-1);
    close(fd);
    if(n<=0 || strcmp(package,"nullsroyale.rel.free")) {LOGE("application identity mismatch");return false;}
    if(pipe2(field_pipe,O_CLOEXEC|O_NONBLOCK)!=0) {LOGE("local field channel unavailable");return false;}
    base=engine_address();
    if(!base) {LOGE("engine not loaded");return false;}
    if(!verified_engine()) return false;
    if(!install_inline_hook(base,full_offset,full_start,reinterpret_cast<void *>(training_full),
                            reinterpret_cast<void **>(&original_full),"Nulls-full-update") ||
       !install_inline_hook(base,alt_offset,alt_start,reinterpret_cast<void *>(training_alt),
                            reinterpret_cast<void **>(&original_alt),"Nulls-alt-update")) return false;
    pthread_t thread;
    if(pthread_create(&thread,nullptr,listen_local,nullptr)) {LOGE("listener creation failed");return false;}
    pthread_detach(thread);
    return true;
}
}
extern "C" JNIEXPORT jint JNICALL JNI_OnLoad(JavaVM *,void *) {
    if(!start()) LOGE("independent channel disabled: startup identity or step binding failed");
    return JNI_VERSION_1_6;
}
