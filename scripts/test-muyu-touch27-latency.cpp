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
}
