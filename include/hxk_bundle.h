// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>
enum { HXK_WAVE32=1, HXK_MVLO=2, HXK_NT=4, HXK_RG16F=8 };
#pragma pack(push,1)
struct HxkLayout {
    char magic[4];
    uint32_t ow,oh,w84,h84,w86,h86,expo,in_x,in_y;
    uint64_t win[4];
    struct { uint64_t offset,size; } role[14];
    uint32_t grid[8][28][2],shift[3][8][3];
};
struct HxkPart { uint32_t offset,size,hash; };
struct HxkHeader {
    char magic[8];
    uint32_t bytes,flags,lw,lh,ow,oh,n_stages;
    HxkPart part[35];
    HxkLayout layout;
    uint32_t hash;
};
#pragma pack(pop)
static_assert(sizeof(HxkHeader)==2836 && sizeof(HxkLayout)==2376,"HXPS5K01 ABI");
static inline uint32_t hxk_hash(const void *p,size_t n){
    const uint8_t *b=(const uint8_t*)p;
    uint32_t h=2166136261u;
    for(size_t i=0;i<n;i++) h=(h^b[i])*16777619u;
    return h;
}
// Pin layouts, templates (including all pushes) and table spans to the two
// replayed profiles. FNV detects damage, it does not authenticate GPU code.
static inline int hxk_header_ok(const HxkHeader *h,uint64_t bytes){
    if(!h || bytes!=h->bytes || bytes>32u*1024*1024 || memcmp(h->magic,"HXPS5K01",8)
       || h->n_stages!=33 || (h->flags&~5u)!=10
       || h->hash!=hxk_hash(h,offsetof(HxkHeader,hash))) return 0;
    // Match the entire pair. A new trace needs its own validated signature,
    // even if its output size is already supported.
    struct Profile { uint32_t lw,lh,ow,oh,layout,constants,tables; };
    static constexpr Profile profiles[] = {
        {1280,720,2560,1440,0x763cbbb2u,0xfcb5ecf4u,0xf1df3bdeu},
        {1280,720,3840,2160,0x16f65d72u,0x09d50d0du,0x92050c73u},
    };
    const Profile *match=nullptr;
    for(const auto& p:profiles)
        if(h->lw==p.lw && h->lh==p.lh && h->ow==p.ow && h->oh==p.oh) match=&p;
    const auto& l=h->layout;
    if(!match || l.ow!=h->ow || l.oh!=h->oh || l.w84!=2*h->ow || l.h84!=2*h->oh ||
       hxk_hash(&l,sizeof l)!=match->layout ||
       h->part[0].size!=7456 || h->part[0].hash!=match->constants ||
       h->part[1].size!=3619700 || h->part[1].hash!=match->tables) return 0;
    uint64_t at=sizeof *h;
    for(unsigned i=0;i<35;i++){
        const HxkPart &p=h->part[i];
        if(p.offset!=at || p.size<20 || p.size%4 || p.size>4u*1024*1024) return 0;
        at+=p.size;
    }
    return at==bytes;
}
static inline int hxk_part_ok(const HxkHeader *h,unsigned i,const void *data,size_t n){
    if(!h || i>=35 || !data || n!=h->part[i].size || n<20 || n%4 || hxk_hash(data,n)!=h->part[i].hash) return 0;
    if(i<2) return 1;
    uint32_t w[5]; memcpy(w,data,sizeof w);
    if(w[0]!=0x07230203u || w[1]>0x10600u || !w[3] || w[4]
       || ((w[2]==0x4832u)!=bool(h->flags&HXK_WAVE32))) return 0;
    if(i!=34) return 1;
    // Check all seven writes in the selected output shape.
    unsigned writes=0;
    const uint8_t *b=(const uint8_t *)data;
    for(size_t at=20;at<n;){
        uint32_t op;
        memcpy(&op,b+at,4);
        size_t len=(op>>16)*4;
        if(!len || len>n-at) return 0;
        if((op&65535)==99){
            uint32_t mask;
            if(len!=20) return 0;
            memcpy(&mask,b+at+16,4);
            if(bool(mask&0x4000)!=bool(h->flags&HXK_NT)) return 0;
            writes++;
        }
        at+=len;
    }
    return writes==7;
}
