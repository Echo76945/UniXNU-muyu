// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

enum Touch27Stage : unsigned { Touch27Read, Touch27Decode, Touch27MatrixGap, Touch27Gate, Touch27Hid,
                               Touch27Copy, Touch27FrameGap, Touch27LiftToValidate, Touch27ValidateToCopy,
                               Touch27CopyToRetire, Touch27StageCount };

namespace touch27_latency {
static constexpr uint32_t limits[] = {1, 2, 4, 8, 16, 32, 64, 128, 256,
                                      512, 1024, 2048, 4096, 8192, 16384};
constexpr uint64_t windowNs = 45ull * 1000000000ull;
constexpr uint64_t resultNs = 20ull * 1000000000ull;
inline bool inWindow(uint64_t start, uint64_t now) {
    return start && now >= start && now - start < windowNs;
}

enum Milestone : unsigned { QueuePending, QueueEmpty, MethodIn, MethodOut, ValidateIn, ValidateOK, CopyOK, MilestoneCount };

// One HID producer publishes immutable lift timestamps; independent observers record only times, not input contents.
struct LiftTrace {
    static constexpr unsigned capacity = 4;
    struct Row { uint64_t lift, first[MilestoneCount]; };
    Row rows[capacity]{};
    unsigned published = 0;

    unsigned count() const { return __atomic_load_n(&published, __ATOMIC_ACQUIRE); }

    void lift(uint64_t at) {
        const unsigned n = __atomic_load_n(&published, __ATOMIC_RELAXED);
        if (!at || n > capacity) return;
        if (n < capacity) rows[n].lift = at;
        __atomic_store_n(&published, n + 1, __ATOMIC_RELEASE);
    }

    // A queue snapshot spans [begin,end]. Do not attribute a snapshot begun before this lift to it.
    void mark(Milestone stage, uint64_t begin, uint64_t end) {
        const unsigned n = count();
        if (!n || n > capacity || stage >= MilestoneCount || end < begin) return;
        auto &row = rows[n - 1];
        if (begin < row.lift) return;
        auto &cell = row.first[stage];
        uint64_t before = __atomic_load_n(&cell, __ATOMIC_RELAXED);
        while ((!before || end < before) &&
               !__atomic_compare_exchange_n(&cell, &before, end, true, __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {}
    }

    Row read(unsigned index) const {
        if (index >= capacity || index >= count()) return {};
        const auto &row = rows[index];
        Row snapshot{};
        snapshot.lift = row.lift;
        for (unsigned i = 0; i < MilestoneCount; ++i)
            snapshot.first[i] = __atomic_load_n(&row.first[i], __ATOMIC_RELAXED);
        return snapshot;
    }
};

// Used under the display work-loop gate. Do not pair by order: more than one request can be pending.
struct SwapTiming {
    struct Entry { const void *request; uint64_t validated, copied; };
    Entry pending[16]{};
    uint64_t timeouts = 0;

    void sync(uint64_t count) {
        if (count == timeouts) return;
        for (auto &entry : pending) entry = {};
        timeouts = count;
    }

    bool remember(const void *request, uint64_t at) {
        if (!request || !at) return false;
        Entry *free = nullptr;
        for (auto &entry : pending) {
            if (entry.request == request) {
                if (entry.copied) entry = {request, at, 0};
                return true;
            }
            if (!entry.request && !free) free = &entry;
        }
        if (!free) return false;
        *free = {request, at, 0};
        return true;
    }

    uint64_t markCopied(const void *request, uint64_t at) {
        if (!request || !at) return 0;
        for (auto &entry : pending) {
            if (entry.request != request || entry.copied || at < entry.validated) continue;
            entry.copied = at;
            return entry.validated;
        }
        return 0;
    }

    uint64_t takeCopied(const void *request) {
        if (!request) return 0;
        for (auto &entry : pending) {
            if (entry.request != request) continue;
            const uint64_t at = entry.copied;
            entry = {};
            return at;
        }
        return 0;
    }
};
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
extern "C" void muyu_touch27_latency_lift(uint64_t);
extern "C" void muyu_touch27_latency_queue(uint64_t, int, int);
