/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include <stdint.h>
#include <stddef.h>
#include "../ShengBattmgr.h"

void *memset(void *destination, int value, size_t size)
{
    uint8_t *bytes = destination;
    for (size_t index = 0; index < size; ++index)
        bytes[index] = (uint8_t)value;
    return destination;
}

static uint32_t get32(const uint8_t *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

static void put32(uint8_t *p, uint32_t value)
{
    p[0] = (uint8_t)value;
    p[1] = (uint8_t)(value >> 8);
    p[2] = (uint8_t)(value >> 16);
    p[3] = (uint8_t)(value >> 24);
}

static uint32_t fixture_value(uint32_t opcode, uint32_t property)
{
    if (opcode == SHENG_BATTMGR_OP_BATTERY_GET) {
        switch (property) {
        case 0: return 1;
        case 2: return 1;
        case 4: return 6600;
        case 7: return 3974000;
        case 9: return (uint32_t)-70000;
        case 13: return 2680;
        case 15: return 4791000;
        case 18: return 7417000;
        case 17: return 8850000;
        case 16: return 169;
        default: return 0;
        }
    }
    if (opcode == SHENG_BATTMGR_OP_USB_GET) {
        switch (property) {
        case 0: return 1;
        case 1: return 4729000;
        case 3: return 456000;
        case 4: return 500000;
        case 5: return 500000;
        default: return 0;
        }
    }
    switch (property) {
    case 0xb6: return 2367000;
    case 0xb7: return 3831000;
    case 0xcf: return 2433000;
    case 0xd0: return 3586000;
    default: return 0;
    }
}

int main(void)
{
    ShengBattmgr manager;
    ShengBatterySnapshot snapshot;
    uint8_t request[SHENG_BATTMGR_REQUEST_BYTES];
    uint8_t reply[SHENG_BATTMGR_REQUEST_BYTES] = {0};
    const uint32_t gauge_properties[4] = {0xb6, 0xb7, 0xcf, 0xd0};
    unsigned gauge_index = 0;

    sheng_battmgr_init(&manager);
    sheng_battmgr_refresh(&manager, 1);
    for (unsigned field = 0; field < BmFields; ++field) {
        if (sheng_battmgr_next(&manager, request) != sizeof request)
            return 1;

        const uint32_t opcode = get32(request + 8);
        const uint32_t property = get32(request + 16);
        if (get32(request) != SHENG_BATTMGR_OWNER || get32(request + 4) != SHENG_BATTMGR_TYPE_REQUEST ||
            opcode == SHENG_BATTMGR_OP_BATTERY_SET || opcode == SHENG_BATTMGR_OP_USB_SET ||
            opcode == SHENG_BATTMGR_OP_BOARD_SET)
            return 2;

        if (opcode == SHENG_BATTMGR_OP_BOARD_GET && gauge_index < 4) {
            if (property != gauge_properties[gauge_index])
                return 3;
            ++gauge_index;
        }

        put32(reply, SHENG_BATTMGR_OWNER);
        put32(reply + 4, SHENG_BATTMGR_TYPE_REQUEST);
        put32(reply + 8, opcode);
        put32(reply + 12, property);
        put32(reply + 16, fixture_value(opcode, property));
        put32(reply + 20, 0);
        if (sheng_battmgr_receive(&manager, reply, sizeof reply) !=
            (field + 1 == BmFields ? BmCycleDone : BmAnswer))
            return 4;
    }

    if (gauge_index != 4)
        return 5;

    sheng_battmgr_snapshot(&manager, &snapshot);
    if (!snapshot.charge_known || snapshot.percent != 65 || snapshot.raw_mah != 4800 ||
        snapshot.full_mah != 7417 || !snapshot.raw_capacity_known || !snapshot.full_capacity_known ||
        !snapshot.external_known || !snapshot.external || !snapshot.status_known || !snapshot.charging ||
        snapshot.voltage_mv != 3974 || snapshot.current_ma != 70 || !snapshot.temperature_valid ||
        snapshot.temperature != 2680 || snapshot.cycles != 169)
        return 6;

    return 0;
}
