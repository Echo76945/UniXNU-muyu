// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../package/Buttons27Core.h"
#include <cassert>

int main() {
    static_assert(muyuPonButtons(0x3f) == 0 && muyuPonButtons(0x80) == 2 &&
                  muyuPonButtons(0x40) == 8 && muyuPonButtons(0xc0) == 10);
    MuyuButtonDebounce state;
    assert(!state.update(true, 2));
    assert(!state.update(true, 0));  // bounce
    assert(!state.update(true, 2));
    assert(!state.update(true, 2));
    assert(state.update(true, 2) && state.stable == 2);
    assert(!state.update(true, 2));
    assert(!state.update(true, 0));
    assert(!state.update(false, 0) && state.stable == 2);
    assert(!state.update(true, 0));
    assert(!state.update(true, 0));
    assert(state.update(true, 0) && state.stable == 0);
    assert(!state.update(true, 10));
    assert(!state.update(true, 10));
    assert(state.update(true, 10) && state.stable == 10);
    assert(!state.update(true, 8));
    assert(!state.update(true, 8));
    assert(state.update(true, 8) && state.stable == 8);
}
