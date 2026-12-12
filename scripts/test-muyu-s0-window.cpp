// SPDX-License-Identifier: MIT
#include <cassert>
#include "../package/SmpS0Probe.h"

int main() {
    using W = MuyuS0Window;
    W window;
    const uint64_t second = 100 + W::sampleDelayNs;
    assert(window.frame(0, 0) == W::Wait);
    assert(window.frame(100, 0) == W::FirstAndPaint);
    assert(!W::afterIdle(100, 99));
    assert(window.frame(99, 0) == W::Wait);
    assert(window.frame(101, 0) == W::PaintFirst);
    assert(window.frame(100 + W::firstNoticeNs - 1, 0) == W::PaintFirst);
    assert(window.frame(100 + W::firstNoticeNs, 0) == W::Wait);
    assert(window.firstPaintsLeft == 0 && window.last == 0);
    assert(window.frame(second - 1, second) == W::Wait);
    assert(window.frame(second, second - 1) == W::Wait);
    assert(window.frame(second + 1, 0) == W::Wait);
    assert(window.frame(second + 1, second + 1) == W::LastAndPaint);
    assert(window.frame(second + W::resultWindowNs, 0) == W::Paint);
    assert(window.frame(second + 1 + W::resultWindowNs, 0) == W::Done);
    assert(window.first == 100 && window.last == second + 1 && window.paints == 2);

    W afterIdle;
    assert(afterIdle.frame(10, 0) == W::FirstAndPaint);
    const uint64_t resumed = 10 + 5 * W::sampleDelayNs;
    assert(afterIdle.frame(resumed, resumed - 100) == W::LastAndPaint);
    assert(afterIdle.last == resumed);
    for (unsigned i = 1; i < W::maxPaints; ++i)
        assert(afterIdle.frame(resumed + i, 0) == W::Paint);
    assert(afterIdle.frame(resumed + W::maxPaints, 0) == W::Done);
    assert(afterIdle.paints == W::maxPaints);

    W firstNotice;
    assert(firstNotice.frame(100, 0) == W::FirstAndPaint);
    for (unsigned i = 1; i < W::maxFirstPaints; ++i)
        assert(firstNotice.frame(100 + i, 0) == W::PaintFirst);
    assert(firstNotice.frame(100 + W::maxFirstPaints, 0) == W::Wait);
    assert(firstNotice.frame(second, second) == W::LastAndPaint);
}
