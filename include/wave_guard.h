// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include <stdint.h>
// Check the complete inline buffer, walking packet boundaries only.
static inline bool hx_w32_guard(const uint32_t *body, uint32_t n, uint32_t expected)
{
    if (!body || !expected) return false;
    uint32_t count = 0;
    for (uint32_t i=0; i<n;) {
        const uint32_t header = body[i];
        if (header == 0x80000000u) { ++i; continue; }
        if ((header >> 30) != 3u) return false;
        const uint32_t words = ((header >> 16) & 0x3fffu) + 2u;
        if (words > n-i) return false;
        const uint32_t op = (header >> 8) & 255u;
        if (op == 0x16u) return false;
        if (op == 0x15u) {
            if (words != 5u || !(body[i+4] & 0x8000u)) return false;
            ++count;
        }
        i += words;
    }
    return count == expected;
}
