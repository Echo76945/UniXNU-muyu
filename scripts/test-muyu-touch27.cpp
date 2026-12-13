#include "../package/Touch27Report.h"
#include <assert.h>
#include <stdio.h>

int main() {
    static_assert(muyuTouchAxis(30479, 30480) == 32767);
    static_assert(muyuTouchAxis(0, 20320, true) == 32767);
    static_assert(muyuTouchAxis(20320, 20320, true) == 0);
    unsigned byReport[4]{}, id = 0, count = 0, bits = 0, depth = 0;
    unsigned page = 0, usage = 0, applications = 0;
    for (unsigned i = 0; i < sizeof(kTouchDescriptor);) {
        const unsigned tag = kTouchDescriptor[i++];
        const unsigned len = tag & 3;
        assert(len < 3 && i + len <= sizeof(kTouchDescriptor));
        const unsigned value = len ? kTouchDescriptor[i] : 0;
        switch (tag & ~3u) {
        case 0x04: page = value; break;
        case 0x08: usage = value; break;
        case 0x84: id = value; assert(id > 0 && id < 4); break;
        case 0x94: count = value; break;
        case 0x74: bits = value; break;
        case 0x80: byReport[id] += count * bits; break;
        case 0xa0:
            if (!depth) {
                assert(value == 1 && applications < 2);
                assert(applications == 0 ? (page == 0x0d && usage == 4) : (page == 1 && usage == 6));
                ++applications;
            }
            ++depth;
            break;
        case 0xc0: assert(depth); --depth; break;
        }
        i += len;
    }
    assert(!depth && applications == 2);
    assert(byReport[1] == 64 && byReport[kTouchReportId] == (kTouchReportSize - 1) * 8);
    const MuyuTouchFinger down[] = {{4, 100, 200}, {2, 32767, 0}};
    MuyuTouchReport first;
    first.build(nullptr, 0, down, 2);
    assert(first.downs == 2 && first.count == 2 && first.bytes[0] == 3 && first.bytes[61] == 2);
    assert(first.startsContact(0) && !first.startsContact(1) && !first.endsContact());
    assert(first.bytes[1] == 3 && first.bytes[2] == 4 && first.bytes[3] == 100 && first.bytes[5] == 200);
    const MuyuTouchFinger move[] = {{2, 1000, 1200}};
    MuyuTouchReport second;
    second.build(first.next, first.count, move, 1);
    assert(second.count == 1 && second.moves == 1 && second.ups == 1 && second.bytes[61] == 2);
    assert(!second.startsContact(first.count) && !second.endsContact());
    assert(second.bytes[1] == 2 && second.bytes[2] == 4 && second.bytes[7] == 3 && second.bytes[8] == 2);
    MuyuTouchReport last;
    last.build(second.next, second.count, nullptr, 0);
    assert(last.count == 0 && last.ups == 1 && last.bytes[2] == 2 && last.bytes[61] == 1);
    assert(!last.startsContact(second.count) && last.endsContact());
    MuyuTouchFinger full[kTouchFingers]{};
    for (unsigned i = 0; i < kTouchFingers; ++i) full[i].id = uint8_t(i + 5);
    auto overflow = full[0];
    overflow.id = 99;
    MuyuTouchReport release;
    release.build(full, kTouchFingers, &overflow, 1);
    assert(release.ups == kTouchFingers && release.downs == 0 && release.count == 0);
    puts("PASS: touchscreen primary usage, keyboard match, report lengths, axes, and contact lifecycle");
}
