// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

// PMK8550 PON peripheral 0x13, real-time status (same wiring as ButtonProbeMuyu).
// Keep the original UniXNU Consumer report layout: bit 1 Power, bit 3 Volume Down.
static constexpr uint8_t muyuPonButtons(uint8_t rt) {
    return ((rt & (1u << 7)) ? 2 : 0) | ((rt & (1u << 6)) ? 8 : 0);
}

struct MuyuButtonDebounce {
    uint8_t candidate = 0, stable = 0, samples = 0;
    bool update(bool valid, uint8_t value) {
        // An observer timeout is not a key release and breaks the sample run.
        if (!valid) { samples = 0; return false; }
        if (!samples || value != candidate) { candidate = value; samples = 1; return false; }
        if (samples < 3) ++samples;
        if (samples != 3 || stable == candidate) return false;
        stable = candidate;
        return true;
    }
};
