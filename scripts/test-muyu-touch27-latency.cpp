// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../package/Touch27Latency.h"
#include <cassert>
#include <cstdio>
#include <thread>

using namespace touch27_latency;

static void testWindowAndHistogram() {
    assert(!inWindow(0, 1) && !inWindow(2, 1));
    assert(inWindow(2, 2) && inWindow(2, 2 + windowNs - 1));
    assert(!inWindow(2, 2 + windowNs));
    assert(spanInWindow(2, 2, 3));
    assert(!spanInWindow(2, 3, 2) && !spanInWindow(2, 1, 3));
    assert(!spanInWindow(2, 2, 2 + windowNs));
    Touch27Latency latency;
    assert(latency.summary().count == 0);
    for (unsigned i = 0; i < 19; ++i) latency.record(2000000);
    latency.record(5100000000ull);
    auto sample = latency.summary();
    assert(sample.count == 20 && sample.meanMs == 256 && sample.p95LimitMs == 2 && sample.maxMs == 5100);
    latency.record(20000000001ull);
    sample = latency.summary();
    assert(sample.count == 21 && sample.p95LimitMs == 8192 && sample.maxMs == 20000);
    Touch27Latency longWait;
    longWait.record(21000001000ull);
    sample = longWait.summary();
    assert(sample.count == 1 && sample.meanMs == 21000 && sample.p95LimitMs == 21001 && sample.maxMs == 21001);
}

static void testSwapTiming() {
    SwapTiming swaps;
    int requests[17]{};
    assert(!swaps.remember(nullptr, 1) && !swaps.remember(&requests[0], 0));
    assert(swaps.remember(&requests[0], 10) && swaps.remember(&requests[1], 20));
    assert(!swaps.remember(&requests[0], 30));
    assert(swaps.markCopied(&requests[1], 19) == 0);
    assert(swaps.markCopied(&requests[1], 21) == 20);
    assert(swaps.markCopied(&requests[1], 22) == 0);
    assert(swaps.markCopied(&requests[0], 23) == 10);
    assert(!swaps.remember(&requests[0], 30));
    const auto retired = swaps.beginRetire(&requests[0]);
    assert(retired.validated == 10 && retired.copied == 23);
    assert(swaps.remember(&requests[0], 30));
    assert(swaps.beginRetire(&requests[0]).copied == 0);
    assert(swaps.beginRetire(&requests[0]).request == nullptr);
    swaps.sync(0);
    assert(swaps.beginRetire(&requests[1]).copied == 21);
    for (unsigned i = 0; i < 16; ++i) assert(swaps.remember(&requests[i], i + 1));
    assert(!swaps.remember(&requests[16], 30));
    swaps.sync(1);
    assert(swaps.markCopied(&requests[15], 35) == 0);
    assert(swaps.remember(&requests[0], 40) && swaps.markCopied(&requests[0], 41) == 40);
}

static void testGestureRetries() {
    Trace trace;
    uint64_t gesture = trace.submitGesture(0, true, false, false, 10);
    assert(gesture == 1);
    trace.finishGesture(gesture, false, false, 11);
    gesture = trace.submitGesture(gesture, true, false, false, 12);
    assert(gesture == 1 && trace.gestureTotal() == 1);
    trace.finishGesture(gesture, true, false, 13);
    trace.submitGesture(gesture, false, true, false, 14);
    trace.finishGesture(gesture, true, false, 15);
    trace.submitGesture(gesture, false, false, true, 16);
    trace.finishGesture(gesture, false, true, 17);
    assert(trace.readGesture(0).time[Trace::HidUp] == 0);
    trace.submitGesture(gesture, false, false, true, 18);
    trace.finishGesture(gesture, true, true, 19);
    const auto first = trace.readGesture(0);
    assert(first.id == gesture && first.closed);
    assert(first.time[Trace::HidSubmit] == 10 && first.time[Trace::HidSuccess] == 13);
    assert(first.time[Trace::ReportMove] == 14 && first.time[Trace::ReportUp] == 16);
    assert(first.time[Trace::HidUp] == 19);
    const auto failedDown = trace.submitGesture(0, true, false, false, 20);
    trace.finishGesture(failedDown, false, false, 21);
    trace.cancelGesture(failedDown, 22);
    const auto abandoned = trace.readGesture(1);
    assert(abandoned.closed && abandoned.time[Trace::Abandoned] == 22 && !abandoned.time[Trace::HidUp]);
    const auto third = trace.submitGesture(0, true, false, false, 30);
    assert(third == 3);
    assert(!trace.markGesture(third, Trace::ReportMove, 29));
}

static void testIndependentRequestIds() {
    Trace trace;
    int a{}, b{};
    const auto requestA = trace.observe(&a, Trace::ValidateBegin, 10);
    const auto gesture = trace.submitGesture(0, true, false, false, 11);
    const auto requestB = trace.observe(&b, Trace::ValidateBegin, 12);
    assert(requestA == 1 && gesture == 1 && requestB == 2);
    assert(trace.uncorrelated == 2 && trace.requestTotal() == 2 && trace.gestureTotal() == 1);
    assert(trace.observe(&a, Trace::ValidateBegin, 13) == 0 && trace.duplicateRequests == 1);
    trace.observe(&a, Trace::ValidateEnd, 14);
    trace.observe(&b, Trace::ValidateEnd, 15);
    trace.observe(&b, Trace::Selected, 16);
    trace.observe(&a, Trace::Selected, 17);
    trace.observe(&a, Trace::CopyBegin, 18);
    assert(!trace.observeId(requestA, Trace::CopyEnd, 17));
    trace.observe(&a, Trace::CopyEnd, 19);
    trace.observe(&a, Trace::TransferDone, 20);
    const auto detached = trace.beginRetire(&a, 21);
    assert(detached == requestA && !trace.requestId(&a));
    const auto reuse = trace.observe(&a, Trace::ValidateBegin, 22);
    assert(reuse == 3);
    assert(trace.observeId(detached, Trace::RetireEnd, 23));
    assert(trace.readRequestId(requestA).time[Trace::RetireEnd] == 23);
    assert(!trace.readRequestId(reuse).time[Trace::RetireEnd]);
    assert(!trace.observeId(detached, Trace::RetireEnd, 24));
    assert(trace.readRequestId(requestB).time[Trace::Selected] == 16);
    assert(trace.readGesture(0).time[Trace::HidUp] == 0);
    assert(!trace.observeId(reuse, Trace::RetireEnd, 24));
    assert(!trace.observeId(requestB, Trace::ValidateBegin, 25));
}

static void testCopyRetryAndTimeout() {
    Trace trace;
    int request{};
    auto id = trace.observe(&request, Trace::ValidateBegin, 10);
    trace.observe(&request, Trace::ValidateEnd, 11);
    trace.observe(&request, Trace::Selected, 12);
    trace.observe(&request, Trace::CopyBegin, 13);
    trace.observe(&request, Trace::TransferFail, 14);
    trace.observe(&request, Trace::CopyBegin, 100);
    trace.observe(&request, Trace::CopyEnd, 102);
    const auto retry = trace.readRequestId(id);
    assert(retry.time[Trace::CopyBegin] == 100 && retry.time[Trace::CopyEnd] == 102);
    assert(retry.time[Trace::TransferFail] == 14);
    assert(retry.copyAttempts == 2 && !retry.retryPending);
    trace.syncTimeouts(1, 103);
    assert(trace.readRequestId(id).closed && trace.readRequestId(id).time[Trace::TimedOut] == 103);
    assert(!trace.requestId(&request));
    const auto next = trace.observe(&request, Trace::ValidateBegin, 104);
    assert(next > id);
    trace.syncTimeouts(2, 0);
    assert(!trace.requestId(&request) && trace.readRequestId(next).closed);
    assert(!trace.observe(&request, Trace::TransferDone, 105));
    trace.accountQueue(106, 105, 0, 1);
    trace.accountQueue(106, 107, 0, 1);
    trace.accountQueue(108, 109, 2, 2);
    assert(trace.queueSnapshots == 2 && trace.queuePending == 1);
    const auto queue = trace.readQueue();
    assert(queue.begin == 108 && queue.end == 109 && queue.head == 2 && queue.tail == 2);
}

static void testCapacityAndLateRetirement() {
    Trace trace;
    int requests[Trace::requests + 1]{};
    uint64_t ids[Trace::requests]{};
    for (unsigned i = 0; i < Trace::requests; ++i)
        ids[i] = trace.observe(&requests[i], Trace::ValidateBegin, i + 1);
    assert(!trace.observe(&requests[Trace::requests], Trace::ValidateBegin, 100));
    assert(trace.requestOverflow == 1);
    trace.observeId(ids[0], Trace::Rejected, 101);
    const auto replacement = trace.observe(&requests[Trace::requests], Trace::ValidateBegin, 102);
    assert(replacement > ids[Trace::requests - 1]);
    assert(!trace.readRequestId(ids[0]).id && trace.readRequestId(ids[1]).id);
    assert(!trace.observeId(ids[0], Trace::RetireEnd, 103));
    Trace gestures;
    for (unsigned i = 0; i < Trace::gestures; ++i) assert(gestures.beginGesture(i + 1));
    assert(!gestures.beginGesture(100) && gestures.gestureOverflow == 1);
    gestures.finishGesture(1, true, true, 101);
    assert(gestures.beginGesture(102) == Trace::gestures + 2);
    assert(gestures.readGesture(0).id == Trace::gestures + 2 && gestures.readGesture(1).id == 2);
}

static void testCoherentSnapshots() {
    Trace trace;
    bool finished = false;
    std::thread writer([&] {
        int request{};
        for (uint64_t i = 1; i <= 20000; ++i) {
            const auto id = trace.beginGesture(i * 10);
            trace.finishGesture(id, true, true, i * 10 + 1);
            trace.observe(&request, Trace::ValidateBegin, i * 10);
            trace.observe(&request, Trace::ValidateEnd, i * 10 + 1);
            trace.observe(&request, Trace::CopyBegin, i * 10 + 2);
            trace.observe(&request, Trace::CopyEnd, i * 10 + 3);
            const auto retiring = trace.beginRetire(&request, i * 10 + 4);
            trace.observeId(retiring, Trace::RetireEnd, i * 10 + 5);
            trace.accountQueue(i * 10, i * 10 + 1, int(i), int(i + 1));
        }
        __atomic_store_n(&finished, true, __ATOMIC_RELEASE);
    });
    do {
        for (unsigned i = 0; i < Trace::gestures; ++i) {
            const auto row = trace.readGesture(i);
            if (!row.id) continue;
            assert(row.first == row.id * 10 && row.last >= row.first);
            assert(row.time[Trace::HidSubmit] == 0 || row.time[Trace::HidSubmit] == row.first);
            assert(row.time[Trace::HidUp] == 0 || row.time[Trace::HidUp] == row.first + 1);
        }
        for (unsigned i = 0; i < Trace::requests; ++i) {
            const auto row = trace.readRequest(i);
            if (!row.id) continue;
            assert(row.first == row.id * 10 && row.last >= row.first);
            assert(row.time[Trace::ValidateBegin] == 0 || row.time[Trace::ValidateBegin] == row.first);
            assert(row.time[Trace::CopyBegin] == 0 || row.time[Trace::CopyBegin] == row.first + 2);
            assert(row.time[Trace::CopyEnd] == 0 || row.time[Trace::CopyEnd] == row.first + 3);
            assert(row.time[Trace::RetireEnd] == 0 || row.time[Trace::RetireEnd] == row.first + 5);
            assert(row.copyAttempts == unsigned(row.time[Trace::CopyBegin] != 0));
        }
        const auto queue = trace.readQueue();
        if (queue.begin) {
            assert(queue.end == queue.begin + 1);
            assert(queue.head == int(queue.begin / 10) && queue.tail == queue.head + 1);
        }
    } while (!__atomic_load_n(&finished, __ATOMIC_ACQUIRE));
    writer.join();
}

int main() {
    testWindowAndHistogram();
    testSwapTiming();
    testGestureRetries();
    testIndependentRequestIds();
    testCopyRetryAndTimeout();
    testCapacityAndLateRetirement();
    testCoherentSnapshots();
    std::puts("PASS: bounded latency, HID retries, independent IDs, coherent snapshots, pointer reuse, copy retries, and timeout cleanup");
}
