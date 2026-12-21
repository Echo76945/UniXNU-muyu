// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include "../../package/MuyuUsbProtocol.h"

int main(void) {
    assert(sizeof(vusb_device) == 18 && vusb_device[0] == 18 && vusb_device[1] == 1);
    assert(sizeof(vusb_config) == 67 && vusb_config[0] == 9 && vusb_config[1] == 2);
    assert(sizeof(vusb_qualifier) == 10 && vusb_qualifier[0] == 10 && vusb_qualifier[1] == 6);

    assert(vusb_request(0x80, 6, 0x0100, 0, 18) == VUSB_DESC);
    assert(vusb_request(0x80, 6, 0x0700, 0, 10) == VUSB_DESC);
    assert(vusb_request(0x80, 6, 0x0000, 0, 18) == VUSB_BAD);
    assert(vusb_request(0x00, 5, 42, 0, 0) == VUSB_ADDRESS);
    assert(vusb_request(0x00, 5, 128, 0, 0) == VUSB_BAD);
    assert(vusb_request(0x00, 9, 1, 0, 0) == VUSB_CONFIG);
    assert(vusb_request(0x00, 9, 2, 0, 0) == VUSB_BAD);
    assert(vusb_request(0x80, 8, 0, 0, 1) == VUSB_GET_CONFIG);
    assert(vusb_request(0x81, 0, 0, 0, 2) == VUSB_STATUS);
    assert(vusb_request(0x82, 0, 0, 0, 2) == VUSB_STATUS);
    assert(vusb_request(0x01, 11, 0, 1, 0) == VUSB_INTERFACE);
    assert(vusb_request(0x81, 10, 0, 1, 1) == VUSB_GET_INTERFACE);
    assert(vusb_request(0x21, 0x20, 0, 0, 7) == VUSB_SET_LINE);
    assert(vusb_request(0xa1, 0x21, 0, 0, 7) == VUSB_GET_LINE);
    assert(vusb_request(0x21, 0x22, 3, 0, 0) == VUSB_CONTROL);
    assert(vusb_request(0x21, 0x22, 4, 0, 0) == VUSB_BAD);
    assert(vusb_request(0x21, 0x23, 0x1234, 0, 0) == VUSB_BREAK);
    assert(vusb_request(0x02, 1, 0, 0x82, 0) == VUSB_CLEAR_HALT);
    assert(vusb_request(0x02, 1, 0, 2, 0) == VUSB_BAD);
    puts("PASS: USB CDC descriptors and request decoder, host-only");
    return 0;
}
