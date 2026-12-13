// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

enum Touch27Stage : unsigned { Touch27Read, Touch27Decode, Touch27MatrixGap, Touch27Gate, Touch27Hid,
                               Touch27Copy, Touch27FrameGap, Touch27ValidateToCopy,
                               Touch27CopyToRetire, Touch27StageCount };

namespace touch27_latency {
static constexpr uint32_t limits[] = {1, 2, 4, 8, 16, 32, 64, 128, 256,
                                      512, 1024, 2048, 4096, 8192, 16384};
constexpr uint64_t windowNs = 45ull * 1000000000ull;
constexpr uint64_t resultNs = 20ull * 1000000000ull;
inline bool inWindow(uint64_t start, uint64_t now) {
    return start && now >= start && now - start < windowNs;
}
inline bool spanInWindow(uint64_t window, uint64_t begin, uint64_t end) {
    return inWindow(window, begin) && inWindow(window, end) && end >= begin;
}

// The HID work loop owns gesture writes; the display gate owns request writes.
// Payload cells are atomic so a concurrent report reader can reject a changed
// generation in one bounded attempt without blocking either producer.
struct Trace {
    static constexpr unsigned gestures = 8, requests = 16;
    enum GestureStage : unsigned { ReportDown, HidSubmit, HidSuccess, ReportMove, ReportUp, HidUp,
                                   Abandoned, GestureStageCount };
    enum RequestStage : unsigned { ValidateBegin, ValidateEnd, Selected, CopyBegin, CopyEnd,
                                   TransferDone, RetireBegin, RetireEnd, Rejected, TransferFail,
                                   TimedOut, RequestStageCount };
    template<unsigned Stages> struct Row {
        uint64_t id = 0, first = 0, last = 0, time[Stages]{};
        uintptr_t request = 0;
        unsigned closed = 0, copyAttempts = 0, retryPending = 0;
    };
    using GestureRow = Row<GestureStageCount>;
    using RequestRow = Row<RequestStageCount>;

private:
    template<unsigned Stages> struct Slot {
        uint64_t version = 0;
        Row<Stages> row{};

        void beginWrite() { __atomic_add_fetch(&version, uint64_t{1}, __ATOMIC_ACQ_REL); }
        void endWrite() { __atomic_add_fetch(&version, uint64_t{1}, __ATOMIC_RELEASE); }
        void reset(uint64_t id, uint64_t at, uintptr_t request = 0) {
            beginWrite();
            __atomic_store_n(&row.id, id, __ATOMIC_RELAXED);
            __atomic_store_n(&row.first, at, __ATOMIC_RELAXED);
            __atomic_store_n(&row.last, at, __ATOMIC_RELAXED);
            __atomic_store_n(&row.request, request, __ATOMIC_RELAXED);
            __atomic_store_n(&row.closed, 0u, __ATOMIC_RELAXED);
            __atomic_store_n(&row.copyAttempts, 0u, __ATOMIC_RELAXED);
            __atomic_store_n(&row.retryPending, 0u, __ATOMIC_RELAXED);
            for (auto &time : row.time) __atomic_store_n(&time, uint64_t{0}, __ATOMIC_RELAXED);
            endWrite();
        }
        Row<Stages> read() const {
            const auto before = __atomic_load_n(&version, __ATOMIC_ACQUIRE);
            if (before & 1) return {};
            Row<Stages> result{};
            result.id = __atomic_load_n(&row.id, __ATOMIC_RELAXED);
            result.first = __atomic_load_n(&row.first, __ATOMIC_RELAXED);
            result.last = __atomic_load_n(&row.last, __ATOMIC_RELAXED);
            result.request = __atomic_load_n(&row.request, __ATOMIC_RELAXED);
            result.closed = __atomic_load_n(&row.closed, __ATOMIC_RELAXED);
            result.copyAttempts = __atomic_load_n(&row.copyAttempts, __ATOMIC_RELAXED);
            result.retryPending = __atomic_load_n(&row.retryPending, __ATOMIC_RELAXED);
            for (unsigned i = 0; i < Stages; ++i)
                result.time[i] = __atomic_load_n(&row.time[i], __ATOMIC_RELAXED);
            __atomic_thread_fence(__ATOMIC_ACQUIRE);
            return before == __atomic_load_n(&version, __ATOMIC_RELAXED) ? result : Row<Stages>{};
        }
        void mark(unsigned stage, uint64_t at, bool close = false, bool detach = false,
                  bool newCopy = false, bool failedCopy = false) {
            beginWrite();
            if (newCopy) {
                __atomic_store_n(&row.time[CopyBegin], uint64_t{0}, __ATOMIC_RELAXED);
                __atomic_store_n(&row.time[CopyEnd], uint64_t{0}, __ATOMIC_RELAXED);
                __atomic_store_n(&row.retryPending, 0u, __ATOMIC_RELAXED);
                __atomic_add_fetch(&row.copyAttempts, 1u, __ATOMIC_RELAXED);
            }
            if (failedCopy) __atomic_store_n(&row.retryPending, 1u, __ATOMIC_RELAXED);
            if (!row.time[stage]) __atomic_store_n(&row.time[stage], at, __ATOMIC_RELAXED);
            __atomic_store_n(&row.last, at, __ATOMIC_RELAXED);
            if (close) __atomic_store_n(&row.closed, 1u, __ATOMIC_RELAXED);
            if (close || detach) __atomic_store_n(&row.request, uintptr_t{0}, __ATOMIC_RELAXED);
            endWrite();
        }
        void close() {
            beginWrite();
            __atomic_store_n(&row.closed, 1u, __ATOMIC_RELAXED);
            __atomic_store_n(&row.request, uintptr_t{0}, __ATOMIC_RELAXED);
            endWrite();
        }
    };
    Slot<GestureStageCount> gestureRows[gestures]{};
    Slot<RequestStageCount> requestRows[requests]{};
    uint64_t nextGesture = 0, nextRequest = 0, timeouts = 0;
    uint64_t queueVersion = 0, queueBegin = 0, queueEnd = 0;
    int queueHead = -1, queueTail = -1;

    template<unsigned Stages, unsigned Count>
    static Slot<Stages> *available(Slot<Stages> (&rows)[Count]) {
        Slot<Stages> *oldest = nullptr;
        for (auto &slot : rows) {
            if (!slot.row.id) return &slot;
            if (slot.row.closed && (!oldest || slot.row.id < oldest->row.id)) oldest = &slot;
        }
        return oldest;
    }
    template<unsigned Stages, unsigned Count>
    static Slot<Stages> *findId(Slot<Stages> (&rows)[Count], uint64_t id) {
        if (id) for (auto &slot : rows) if (slot.row.id == id) return &slot;
        return nullptr;
    }
    Slot<RequestStageCount> *findRequest(const void *request) {
        if (request) for (auto &slot : requestRows)
            if (!slot.row.closed && slot.row.request == reinterpret_cast<uintptr_t>(request)) return &slot;
        return nullptr;
    }
    static uint64_t nextId(uint64_t &counter) {
        if (counter == UINT64_MAX) return 0;
        return __atomic_add_fetch(&counter, uint64_t{1}, __ATOMIC_RELAXED);
    }
    static void increment(unsigned &counter) { __atomic_add_fetch(&counter, 1u, __ATOMIC_RELAXED); }

public:
    unsigned gestureOverflow = 0, requestOverflow = 0, duplicateRequests = 0, invalidEvents = 0;
    unsigned uncorrelated = 0, queueSnapshots = 0, queuePending = 0;

    GestureRow readGesture(unsigned slot) const { return slot < gestures ? gestureRows[slot].read() : GestureRow{}; }
    RequestRow readRequest(unsigned slot) const { return slot < requests ? requestRows[slot].read() : RequestRow{}; }
    RequestRow readRequestId(uint64_t id) const {
        if (id) for (const auto &slot : requestRows) {
            const auto row = slot.read();
            if (row.id == id) return row;
        }
        return {};
    }
    uint64_t gestureTotal() const { return __atomic_load_n(&nextGesture, __ATOMIC_RELAXED); }
    uint64_t requestTotal() const { return __atomic_load_n(&nextRequest, __ATOMIC_RELAXED); }
    uint64_t requestId(const void *request) {
        const auto *slot = findRequest(request);
        return slot ? slot->row.id : 0;
    }

    uint64_t beginGesture(uint64_t at) {
        if (!at) return 0;
        const auto id = nextId(nextGesture);
        auto *slot = available(gestureRows);
        if (!id || !slot) { increment(gestureOverflow); return 0; }
        slot->reset(id, at);
        slot->mark(ReportDown, at);
        slot->mark(HidSubmit, at);
        return id;
    }
    bool markGesture(uint64_t id, GestureStage stage, uint64_t at) {
        auto *slot = findId(gestureRows, id);
        if (!slot || slot->row.closed || stage >= GestureStageCount || !at) return false;
        if (at < slot->row.last) { increment(invalidEvents); return false; }
        slot->mark(stage, at, stage == HidUp || stage == Abandoned);
        return true;
    }
    uint64_t submitGesture(uint64_t id, bool down, bool move, bool up, uint64_t at) {
        if (!at) return id;
        if (!id && down) id = beginGesture(at);
        if (move) markGesture(id, ReportMove, at);
        if (up) markGesture(id, ReportUp, at);
        return id;
    }
    void finishGesture(uint64_t id, bool success, bool up, uint64_t at) {
        if (!success) return;
        markGesture(id, HidSuccess, at);
        if (up) markGesture(id, HidUp, at);
    }
    void cancelGesture(uint64_t id, uint64_t at) { markGesture(id, Abandoned, at); }

    uint64_t beginRequest(const void *request, uint64_t at) {
        if (!request || !at) return 0;
        if (findRequest(request)) { increment(duplicateRequests); return 0; }
        const auto id = nextId(nextRequest);
        increment(uncorrelated);
        auto *slot = available(requestRows);
        if (!id || !slot) { increment(requestOverflow); return 0; }
        slot->reset(id, at, reinterpret_cast<uintptr_t>(request));
        return id;
    }
    bool observeId(uint64_t id, RequestStage stage, uint64_t at) {
        auto *slot = findId(requestRows, id);
        if (!slot || slot->row.closed || stage >= RequestStageCount || !at) return false;
        auto &row = slot->row;
        if (at < row.last) { increment(invalidEvents); return false; }
        const bool newCopy = stage == CopyBegin && (!row.time[CopyBegin] || row.retryPending);
        if (row.time[stage] && stage != TransferFail && !newCopy) return false;
        if (stage <= RetireEnd) {
            for (unsigned later = stage + 1; later <= RetireEnd; ++later)
                if (row.time[later] && !(newCopy && later == CopyEnd)) { increment(invalidEvents); return false; }
        }
        if (stage == Rejected && row.time[ValidateEnd]) return false;
        if (stage == RetireEnd && !row.time[RetireBegin]) return false;
        slot->mark(stage, at, stage == RetireEnd || stage == Rejected || stage == TimedOut,
                   stage == RetireBegin, newCopy, stage == TransferFail);
        return true;
    }
    uint64_t observe(const void *request, RequestStage stage, uint64_t at) {
        if (!request || !at || stage >= RequestStageCount || stage == RetireEnd) return 0;
        auto *slot = findRequest(request);
        uint64_t id = slot ? slot->row.id : 0;
        if (stage == ValidateBegin) id = beginRequest(request, at);
        if (id) observeId(id, stage, at);
        return id;
    }
    uint64_t beginRetire(const void *request, uint64_t at) {
        auto *slot = findRequest(request);
        const uint64_t id = slot ? slot->row.id : 0;
        return observeId(id, RetireBegin, at) ? id : 0;
    }
    void syncTimeouts(uint64_t count, uint64_t at) {
        if (count == timeouts) return;
        timeouts = count;
        for (auto &slot : requestRows) {
            if (!slot.row.id || slot.row.closed) continue;
            if (at && at >= slot.row.last) slot.mark(TimedOut, at, true);
            else slot.close();
        }
    }
    void accountQueue(uint64_t begin, uint64_t end, int head, int tail) {
        if (!begin || end < begin || head < 0 || tail < 0) return;
        __atomic_add_fetch(&queueVersion, uint64_t{1}, __ATOMIC_ACQ_REL);
        __atomic_store_n(&queueBegin, begin, __ATOMIC_RELAXED);
        __atomic_store_n(&queueEnd, end, __ATOMIC_RELAXED);
        __atomic_store_n(&queueHead, head, __ATOMIC_RELAXED);
        __atomic_store_n(&queueTail, tail, __ATOMIC_RELAXED);
        __atomic_add_fetch(&queueVersion, uint64_t{1}, __ATOMIC_RELEASE);
        increment(queueSnapshots);
        if (head != tail) increment(queuePending);
    }
    struct QueueSnapshot { uint64_t begin, end; int head, tail; };
    QueueSnapshot readQueue() const {
        const auto before = __atomic_load_n(&queueVersion, __ATOMIC_ACQUIRE);
        if (before & 1) return {};
        QueueSnapshot result{__atomic_load_n(&queueBegin, __ATOMIC_RELAXED),
            __atomic_load_n(&queueEnd, __ATOMIC_RELAXED), __atomic_load_n(&queueHead, __ATOMIC_RELAXED),
            __atomic_load_n(&queueTail, __ATOMIC_RELAXED)};
        __atomic_thread_fence(__ATOMIC_ACQUIRE);
        return before == __atomic_load_n(&queueVersion, __ATOMIC_RELAXED) ? result : QueueSnapshot{};
    }
};

// Used under the display gate. Detach before calling original completion,
// which can reenter validation and reuse the request pointer.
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
            if (entry.request == request) return false;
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
    Entry beginRetire(const void *request) {
        if (request) for (auto &entry : pending) {
            if (entry.request != request) continue;
            const Entry result = entry;
            entry = {};
            return result;
        }
        return {};
    }
};
}

// Fixed memory and no allocation on input/display paths. Histograms are
// approximate snapshots while sampling and stable after the bounded window.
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
extern "C" uint64_t muyu_touch27_latency_hid_submit(uint64_t, uint64_t, bool, bool, bool);
extern "C" void muyu_touch27_latency_hid_result(uint64_t, int, int);
extern "C" void muyu_touch27_latency_hid_cancel(uint64_t);
extern "C" void muyu_touch27_latency_queue(uint64_t, int, int);
extern "C" void muyu_touch27_latency_validate_begin(const void *);
extern "C" void muyu_touch27_latency_selected(const void *);
extern "C" void muyu_touch27_latency_copy_stage(const void *, bool);
extern "C" uint64_t muyu_touch27_latency_retiring(const void *);
extern "C" void muyu_touch27_latency_retire_end(uint64_t);
extern "C" unsigned muyu_touch27_latency_report(char *, unsigned);
extern "C" void muyu_touch27_latency_publish();
