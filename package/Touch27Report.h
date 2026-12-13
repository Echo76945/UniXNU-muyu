// SPDX-License-Identifier: BSD-2-Clause-Patent
// The first application supplies the primary usage at service registration.
// Keep the keyboard usage pair for matching the native 24A446 event driver.
#pragma once
#include <stdint.h>

constexpr unsigned kTouchFingers = 10;
constexpr unsigned kTouchReportSize = 1 + kTouchFingers * 6 + 1;
constexpr uint8_t kTouchReportId = 3;
#define MUYU_FINGER_DESC \
    0x09,0x22,0xa1,0x02, 0x09,0x42,0x15,0x00,0x25,0x01,0x75,0x01,0x95,0x01,0x81,0x02, \
    0x09,0x47,0x81,0x02, 0x75,0x06,0x95,0x01,0x81,0x03, \
    0x09,0x51,0x75,0x08,0x95,0x01,0x15,0x00,0x26,0xff,0x00,0x81,0x02, \
    0x05,0x01,0x09,0x30,0x15,0x00,0x26,0xff,0x7f,0x75,0x10,0x95,0x01,0x81,0x02, \
    0x09,0x31,0x81,0x02, 0x05,0x0d,0xc0,
constexpr uint8_t kTouchDescriptor[] = {
    0x05,0x0d,0x09,0x04,0xa1,0x01,0x85,kTouchReportId,
    MUYU_FINGER_DESC MUYU_FINGER_DESC MUYU_FINGER_DESC MUYU_FINGER_DESC MUYU_FINGER_DESC
    MUYU_FINGER_DESC MUYU_FINGER_DESC MUYU_FINGER_DESC MUYU_FINGER_DESC MUYU_FINGER_DESC
    0x09,0x54,0x75,0x08,0x95,0x01,0x15,0x00,0x26,0xff,0x00,0x81,0x02,0xc0,
    0x05,0x01,0x09,0x06,0xa1,0x01,0x85,0x01,
    0x05,0x07,0x19,0xe0,0x29,0xe7,0x15,0x00,0x25,0x01,0x75,0x01,0x95,0x08,0x81,0x02,
    0x75,0x08,0x95,0x01,0x81,0x03,0x19,0x00,0x29,0x65,0x15,0x00,0x25,0x65,
    0x75,0x08,0x95,0x06,0x81,0x00,0xc0,
};
#undef MUYU_FINGER_DESC

struct MuyuTouchFinger {
    uint8_t id;
    uint16_t x, y;
};

constexpr uint16_t muyuTouchAxis(int value, int extent, bool mirror = false) {
    const int clamped = value < 0 ? 0 : (value >= extent ? extent - 1 : value);
    return static_cast<uint16_t>((mirror ? extent - 1 - clamped : clamped) * 32767 / (extent - 1));
}

struct MuyuTouchReport {
    uint8_t bytes[kTouchReportSize] = {kTouchReportId};
    MuyuTouchFinger next[kTouchFingers]{};
    unsigned count = 0;
    unsigned downs = 0, moves = 0, ups = 0;

    bool startsContact(unsigned previousCount) const { return !previousCount && count; }
    bool endsContact() const { return ups && !count; }

    void put(unsigned slot, MuyuTouchFinger finger, uint8_t flags) {
        uint8_t *p = bytes + 1 + slot * 6;
        p[0] = flags; p[1] = finger.id;
        p[2] = uint8_t(finger.x); p[3] = uint8_t(finger.x >> 8);
        p[4] = uint8_t(finger.y); p[5] = uint8_t(finger.y >> 8);
    }

    // Keep active IDs stable; reserve report slots for releases before admitting
    // new fingers. Commit next[] only after handleReport succeeds.
    void build(const MuyuTouchFinger *old, unsigned oldCount,
               const MuyuTouchFinger *input, unsigned inputCount) {
        unsigned used = 0;
        for (unsigned i = 0; i < oldCount; ++i) {
            const MuyuTouchFinger *match = nullptr;
            for (unsigned j = 0; j < inputCount; ++j)
                if (input[j].id == old[i].id) { match = input + j; break; }
            if (!match) { put(used++, old[i], 2); ++ups; }
            else {
                put(used++, *match, 3); next[count++] = *match;
                if (match->x != old[i].x || match->y != old[i].y) ++moves;
            }
        }
        for (unsigned i = 0; i < inputCount && used < kTouchFingers; ++i) {
            bool held = false;
            for (unsigned j = 0; j < count; ++j) held |= next[j].id == input[i].id;
            if (!held && input[i].id) { put(used++, input[i], 3); next[count++] = input[i]; ++downs; }
        }
        bytes[kTouchReportSize - 1] = uint8_t(used);
    }
};
