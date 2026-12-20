// SPDX-License-Identifier: BSD-2-Clause-Patent
// Symbols UkeSleep references that the Muyu board does not provide.  The
// watchdog tick is optional; the Wifi AHB wake hook belongs to the Wifi
// bring-up stage.
extern "C" void uke_gunyah_wdt_sleep_tick(void) {}
extern "C" void uke_wifi_ahb_wake(void) {}
