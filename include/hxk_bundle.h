// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>
enum { HXK_WAVE32=1, HXK_MVLO=2, HXK_NT=4, HXK_RG16F=8, HXK_FLAG_RO_WEIGHTS=16, HXK_NT_STACK=32 };
// HXK_FLAG_RO_WEIGHTS: the eight large stages read their static weight table through a NonWritable
// SSBO at binding 14, bound to the same arena window as binding 12. Clear in every older pack.
// HXK_RG16F describes the source bundle ABI. Runtime history storage is selected independently.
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
// Exposure sums and reduction. Older code gave each the 8,294,400 bytes of the capture.
// Hybrid's finish: K's 1440p output, then for LS1 its RGBA8 copy, the 5120x2880 R16F residual and a 256-byte UBO slot.
static constexpr uint32_t HXK_MID_BYTES=2560u*1440u*8u, HXK_LS1_PRE_BYTES=2560u*1440u*4u, HXK_LS1_NET_BYTES=5120u*2880u*2u;
static constexpr uint32_t HXK_LS1_BYTES=HXK_LS1_PRE_BYTES+HXK_LS1_NET_BYTES+256u;
static constexpr uint32_t HXK_EXPO_FULL=8294400u, HXK_EXPO_SMALL=65536u;
static_assert(sizeof(HxkHeader)==2836 && sizeof(HxkLayout)==2376,"HXPS5K01 ABI");
static inline uint32_t hxk_hash(const void *p,size_t n){
    const uint8_t *b=(const uint8_t*)p;
    uint32_t h=2166136261u;
    for(size_t i=0;i<n;i++) h=(h^b[i])*16777619u;
    return h;
}
// Pin layouts, templates (including all pushes) and table spans to the three
// replayed profiles. FNV detects damage, it does not authenticate GPU code.
static inline int hxk_header_ok(const HxkHeader *h,uint64_t bytes){
    if(!h || bytes!=h->bytes || bytes>32u*1024*1024 || memcmp(h->magic,"HXPS5K01",8)
       || h->n_stages!=33 || (h->flags&~53u)!=10 || ((h->flags&HXK_NT_STACK) && (h->flags&HXK_NT))
       || h->hash!=hxk_hash(h,offsetof(HxkHeader,hash))) return 0;
    // Match the entire pair. A new trace needs its own validated signature,
    // even if its output size is already supported.
    struct Profile { uint32_t lw,lh,ow,oh,layout,constants,tables; };
    // KLY1 describes the output grid and arena, identical for both 1440p traces.
    // The input-specific parameters and lookup page are pinned by constants and tables.
    static constexpr Profile profiles[] = {
        {1280,720,2560,1440,0x763cbbb2u,0xfcb5ecf4u,0xf1df3bdeu},
        {1920,1080,2560,1440,0x763cbbb2u,0x4f34b80bu,0x297a050fu},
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
    // The two 1440p captures share layout, but require distinct output shaders.
    if(h->flags&HXK_NT_STACK){
        // Pin the ordered input/network hashes and the exact history-only output.
        static constexpr uint32_t buffers[2][2]={{0xe8144c47u,0xe4168175u},{0x1f1839f9u,0x581aba33u}};
        static constexpr uint32_t history[3][2]={{0x1d19d363u,0xcca77257u},{0xb6f03666u,0x8172ef2au},
                                                 {0x6a352dc9u,0xa92eb9cdu}};
        uint32_t hashes[28]={h->part[5].hash};
        for(unsigned i=1;i<28;i++) hashes[i]=h->part[i+6].hash;
        unsigned wave=h->flags&HXK_WAVE32;
        if(hxk_hash(hashes,sizeof hashes)!=buffers[bool(h->flags&HXK_FLAG_RO_WEIGHTS)][wave] ||
           h->part[34].hash!=history[h->oh==2160?2:h->lh==1080][wave]) return 0;
    } else if(h->oh==1440){
        // Per input: base, Wave32, NT, Wave32+NT. RO never modifies part 34.
        static constexpr uint32_t output[2][4]={
            {0x6b374172u,0xaf4051b6u,0xdd95a063u,0x38f07957u},
            {0x18dec413u,0x6181f157u,0x757164e6u,0x145b73aau}
        };
        unsigned flavour=(h->flags & HXK_WAVE32) | ((h->flags & HXK_NT)>>1);
        if(h->part[34].hash!=output[h->lh==1080][flavour]) return 0;
    }
    uint64_t at=sizeof *h;
    for(unsigned i=0;i<35;i++){
        const HxkPart &p=h->part[i];
        if(p.offset!=at || p.size<20 || p.size%4 || p.size>4u*1024*1024) return 0;
        at+=p.size;
    }
    return at==bytes;
}
// Bytes each exposure buffer needs. The three shaders have three storage accesses to them:
//   expo_sum     writes word g, the workgroup index, g < expo (one row of l.expo groups)
//   dump_reduce  reads word i (+ constants[296]/4, 0) only while i < constants[288] (== expo), writes word constants[304]/4 (0)
//   dump_expo    reads word constants[592]/4 (0)
// expo is 450 at 1440p and 113 at 2160p, so at most 1,800 bytes. The layout and constants are
// pinned by hxk_header_ok. The proof holds for these exact shaders, in base or Wave32 marking.
// Anything else keeps the full size. The descriptor range is the buffer, so the GPU clamps to it.
static inline uint32_t hxk_expo_bytes(const HxkHeader *h){
    static constexpr uint32_t size[3]={13912,5848,1644};
    static constexpr uint32_t hash[2][3]={{0xa300b0a3u,0x7c84c8abu,0x30025deeu},
                                          {0xce97d92bu,0xec82df73u,0x4e328326u}};
    if(!h->layout.expo || h->layout.expo>HXK_EXPO_SMALL/4) return HXK_EXPO_FULL;
    for(unsigned i=0;i<3;i++)
        if(h->part[i+2].size!=size[i] || h->part[i+2].hash!=hash[h->flags&HXK_WAVE32][i]) return HXK_EXPO_FULL;
    return HXK_EXPO_SMALL;
}
static inline bool hxk_ro_part(unsigned i){ return (i>=7 && i<11) || (i>=30 && i<34); } // ENC0-3, DEC3-0
// Binding 14 must exist, read-only, exactly where the header says and nowhere else.
static inline bool hxk_ro_ok(const uint8_t *b,size_t n,bool want){
    uint32_t id=0,count=0,read_only=0,storage=0;
    for(unsigned pass=0;pass<2;pass++)
        for(size_t at=20;at<n;){
            uint32_t w[4]={};
            memcpy(w,b+at,4);
            const size_t len=(w[0]>>16)*4;
            if(!len || len>n-at) return false;
            memcpy(w,b+at,len<16?len:16);
            const uint32_t op=w[0]&65535;
            if(!pass && op==71 && len==16 && w[2]==33 && w[3]==14) { id=w[1]; count++; }
            if(pass && op==71 && len==12 && w[1]==id && w[2]==24) read_only++;
            if(pass && op==59 && len==16 && w[2]==id && w[3]==12) storage++;
            at+=len;
        }
    return want ? count==1 && read_only==1 && storage==1 : !count;
}
static inline int hxk_part_ok(const HxkHeader *h,unsigned i,const void *data,size_t n){
    if(!h || i>=35 || !data || n!=h->part[i].size || n<20 || n%4 || hxk_hash(data,n)!=h->part[i].hash) return 0;
    if(i<2) return 1;
    uint32_t w[5]; memcpy(w,data,sizeof w);
    if(w[0]!=0x07230203u || w[1]>0x10600u || !w[3] || w[4]
       || ((w[2]==0x4832u)!=bool(h->flags&HXK_WAVE32))) return 0;
    if(!hxk_ro_ok((const uint8_t *)data,n,(h->flags&HXK_FLAG_RO_WEIGHTS) && hxk_ro_part(i))) return 0;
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
            // Pinned output order is four final writes followed by histories 9..11.
            bool nt=(h->flags&HXK_NT) || ((h->flags&HXK_NT_STACK) && writes>=4);
            if(bool(mask&0x4000)!=nt) return 0;
            writes++;
        }
        at+=len;
    }
    return writes==7;
}
