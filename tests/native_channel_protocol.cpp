#include "protocol.h"
extern "C" __declspec(dllexport) int check(const Request *q,int mode) {
    BattleEpoch e;
    e.observe(0xabc,1,200);
    if(mode==1) e.observe(0xabc,1,199);
    if(mode==2) e.observe(0xabc,2,201);
    if(mode==3) e.observe(0xdef,3,202);
    return e.check(*q);
}
