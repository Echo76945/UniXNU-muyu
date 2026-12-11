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
}
