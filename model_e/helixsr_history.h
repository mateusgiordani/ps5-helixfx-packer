// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include <stdint.h>

// One state per history pair. Plan without advancing on skipped render calls.
struct HxHistory {
    struct Step {
        uint64_t call, sequence;
        float jitterX, jitterY, previousX, previousY;
        bool reset;
        unsigned slot() const { return unsigned(sequence & 1u); }
    };
    uint64_t last=0, committed=0;
    float x=0, y=0;
    Step plan(uint64_t call, float jx, float jy, bool cut=false) const {
        const bool reset=!committed || cut || call!=last+1;
        return {call,committed,jx,jy,reset?jx:x,reset?jy:y,reset};
    }
    bool commit(const Step& step) {
        if(step.sequence!=committed || (committed && step.call<=last)) return false;
        last=step.call;
        x=step.jitterX;
        y=step.jitterY;
        ++committed;
        return true;
    }
};
