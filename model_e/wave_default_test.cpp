// SPDX-License-Identifier: GPL-3.0-only
#include <cassert>
#include <cstdio>
#include <fstream>
#include <vector>
#include "hx_bundle.h"
#include "wave_guard.h"
int main(int argc,char** argv) {
    assert(argc>=2);
    for(int i=1;i<argc;i++){
        std::ifstream f(argv[i],std::ios::binary);
        assert(f);
        std::vector<uint8_t> bytes((std::istreambuf_iterator<char>(f)),{});
        HxBundleView v{};
        assert(hx_bundle_parse(bytes.data(),bytes.size(),&v));
        const bool w32=strstr(argv[i],"model-e-w32-")!=nullptr;
        assert(v.hdr.flags==(w32?6u:3u));
        for(unsigned k=0;k<v.hdr.n_pipes;k++){
            uint32_t id;
            memcpy(&id,v.blob+v.pipes[k].spv_off+8,4);
            assert((id==0x4832u)==w32);
        }
        for(unsigned j=0;j<3;j++){
            const auto &plan=v.plans[j];
            std::vector<uint32_t> b;
            for(unsigned n=0;n<plan.count;n++){
                auto &job=v.dispatches[plan.start+n];
                b.insert(b.end(),{0xc0031500u,job.x,job.y,job.z,0x8041u});
            }
            assert(hx_w32_guard(b.data(),b.size(),plan.count));
            for(unsigned n=4;n<b.size();n+=5){
                b[n]^=0x8000;
                assert(!hx_w32_guard(b.data(),b.size(),plan.count));
                b[n]^=0x8000;
            }
        }
        printf("OK %s (%u pipes)\n",argv[i],v.hdr.n_pipes);
        bytes.back()^=1;
        assert(!hx_bundle_parse(bytes.data(),bytes.size(),&v));
    }
}
