// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

enum Touch27Stage : unsigned { Touch27Read, Touch27Decode, Touch27MatrixGap, Touch27Gate, Touch27Hid,
                               Touch27Copy, Touch27FrameGap, Touch27StageCount };

namespace touch27_latency {
static constexpr uint32_t limits[] = {1, 2, 4, 8, 16, 32, 64, 128, 256,
                                      512, 1024, 2048, 4096, 8192, 16384};
constexpr uint64_t windowNs = 45ull * 1000000000ull;
constexpr uint64_t resultNs = 20ull * 1000000000ull;
inline bool inWindow(uint64_t start, uint64_t now) {
    return start && now >= start && now - start < windowNs;
}
}

// Fixed memory and no allocation on the input and display paths. The overlay
// takes an approximate snapshot without locking either producer's work loop.
struct Touch27Latency {
    static constexpr unsigned bucketCount = sizeof(touch27_latency::limits) / sizeof(uint32_t);
    uint64_t totalUs = 0;
    uint32_t peakUs = 0;
    uint32_t bins[bucketCount + 1]{};

    void record(uint64_t elapsedNs) {
        const uint64_t us = elapsedNs / 1000;
        const uint32_t sample = us > UINT32_MAX ? UINT32_MAX : static_cast<uint32_t>(us);
        unsigned bin = 0;
        while (bin < bucketCount && sample > touch27_latency::limits[bin] * 1000u) ++bin;
        __atomic_add_fetch(&totalUs, sample, __ATOMIC_RELAXED);
        uint32_t peak = __atomic_load_n(&peakUs, __ATOMIC_RELAXED);
        while (sample > peak && !__atomic_compare_exchange_n(&peakUs, &peak, sample, true,
                                                             __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {}
        __atomic_add_fetch(&bins[bin], 1u, __ATOMIC_RELAXED);
    }

    struct Summary { uint32_t count, meanMs, p95LimitMs, maxMs; };
    Summary summary() const {
        uint32_t counts[bucketCount + 1], count = 0;
        for (unsigned i = 0; i <= bucketCount; ++i) {
            counts[i] = __atomic_load_n(&bins[i], __ATOMIC_RELAXED);
            count += counts[i];
        }
        if (!count) return {};
        unsigned bin = 0;
        uint32_t rank = count - count / 20;
        while (bin < bucketCount && rank > counts[bin]) rank -= counts[bin++];
        const uint64_t peak = __atomic_load_n(&peakUs, __ATOMIC_RELAXED);
        return {count, static_cast<uint32_t>(__atomic_load_n(&totalUs, __ATOMIC_RELAXED) / count / 1000),
                bin < bucketCount ? touch27_latency::limits[bin] : static_cast<uint32_t>((peak + 999) / 1000),
                static_cast<uint32_t>((peak + 999) / 1000)};
    }
};

extern "C" void muyu_touch27_latency_arm();
extern "C" uint64_t muyu_touch27_latency_clock();
extern "C" uint64_t muyu_touch27_latency_now();
extern "C" void muyu_touch27_latency_sample(Touch27Stage, uint64_t, uint64_t);
