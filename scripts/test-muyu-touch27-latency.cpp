// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../package/Touch27Latency.h"
#include <cassert>

int main() {
    using touch27_latency::inWindow;
    using touch27_latency::windowNs;
    assert(!inWindow(0, 1));
    assert(!inWindow(2, 1));
    assert(inWindow(2, 2));
    assert(inWindow(2, 2 + windowNs - 1));
    assert(!inWindow(2, 2 + windowNs));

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

    touch27_latency::SwapTiming swaps;
    int requests[17]{};
    assert(!swaps.remember(nullptr, 1) && !swaps.remember(&requests[0], 0));
    assert(swaps.remember(&requests[0], 10) && swaps.remember(&requests[1], 20));
    assert(swaps.remember(&requests[0], 30));
    assert(swaps.markCopied(&requests[1], 19) == 0);
    assert(swaps.markCopied(&requests[1], 21) == 20);
    assert(swaps.markCopied(&requests[1], 22) == 0);
    assert(swaps.markCopied(&requests[0], 23) == 10);
    assert(swaps.takeCopied(&requests[0]) == 23);
    swaps.sync(0);
    assert(swaps.takeCopied(&requests[1]) == 21);
    assert(swaps.takeCopied(&requests[1]) == 0);
    for (unsigned i = 0; i < 16; ++i) assert(swaps.remember(&requests[i], i + 1));
    assert(!swaps.remember(&requests[16], 30));
    assert(swaps.markCopied(&requests[0], 32) == 1);
    swaps.sync(1);
    assert(swaps.takeCopied(&requests[0]) == 0 && swaps.markCopied(&requests[15], 35) == 0);
    assert(swaps.remember(&requests[0], 40) && swaps.markCopied(&requests[0], 41) == 40);
    assert(swaps.remember(&requests[0], 50) && swaps.takeCopied(&requests[0]) == 0);
    assert(swaps.remember(&requests[0], 60) && swaps.markCopied(&requests[0], 61) == 60);
    assert(swaps.takeCopied(&requests[0]) == 61);

    using namespace touch27_latency;
    LiftTrace lifts;
    lifts.mark(QueueEmpty, 1, 2);
    assert(lifts.read(0).lift == 0);
    lifts.lift(10);
    lifts.mark(QueueEmpty, 9, 11); // snapshot started before release
    lifts.mark(QueueEmpty, 18, 17); // invalid clock order
    assert(lifts.read(0).first[QueueEmpty] == 0);
    lifts.mark(QueuePending, 13, 16);
    lifts.mark(QueuePending, 11, 14); // earlier completion published later
    lifts.mark(QueuePending, 18, 20);
    lifts.mark(QueueEmpty, 21, 23);
    lifts.mark(MethodIn, 25, 25);
    lifts.mark(ValidateOK, 27, 27);
    assert(lifts.read(0).first[QueuePending] == 14 && lifts.read(0).first[QueueEmpty] == 23);
    assert(lifts.read(0).first[MethodIn] == 25 && lifts.read(0).first[ValidateOK] == 27);
    lifts.lift(30);
    lifts.mark(CopyOK, 28, 28); // late observation from before the second release
    assert(lifts.read(1).first[CopyOK] == 0 && lifts.read(0).first[CopyOK] == 0);
    lifts.mark(CopyOK, 32, 32);
    assert(lifts.read(1).first[CopyOK] == 32);
    for (unsigned i = 2; i <= LiftTrace::capacity; ++i) lifts.lift(30 + i * 10);
    lifts.mark(CopyOK, 100, 100);
    assert(lifts.read(LiftTrace::capacity - 1).first[CopyOK] == 0);
    assert(lifts.read(LiftTrace::capacity).lift == 0);
}
