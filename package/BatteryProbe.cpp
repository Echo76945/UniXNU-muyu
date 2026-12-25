// SPDX-License-Identifier: BSD-2-Clause-Patent
// Starts the battery power source (ShengBattery.cpp) whenever the audio DSP runs (adsp=2: the values come from the DSP's battery
// manager); battery=0 leaves it off, battery=1 asks for it without the DSP argument. OSKext runs ShengBattery.cpp's
// __mod_init_func constructor before this module start routine, so no second module-registration pass is needed here.
#include <IOKit/IOService.h>
#include <mach/kmod.h>
#include <pexpert/pexpert.h>

extern "C" void sheng_battery_start(void);
// See ShengBattery.cpp for the meaning of each entry.
extern "C" {volatile int32_t native_battery_stats[16];}

extern "C" void sheng_battery_probe(void) {
    unsigned enabled = 0, adsp = 0;
    if (!PE_parse_boot_argn("battery", &enabled, sizeof enabled)) enabled = PE_parse_boot_argn("adsp", &adsp, sizeof adsp) && adsp == 2;
    if (enabled != 1 || native_battery_stats[0]) return;
    sheng_battery_start();
}
