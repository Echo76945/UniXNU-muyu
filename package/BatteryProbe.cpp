// SPDX-License-Identifier: BSD-2-Clause-Patent
// Starts the battery power source (ShengBattery.cpp) whenever the audio DSP runs (adsp=2: the values come from the DSP's battery
// manager); battery=0 leaves it off. An OSKext bundle runs its own constructor.
// The built-in archive removes that constructor from the automatic init list.
#include <IOKit/IOService.h>
#include <mach/kmod.h>
#include <pexpert/pexpert.h>

#if defined(MUYU_BATTERY_BUILTIN) && MUYU_BATTERY_BUILTIN
extern "C" kmod_info_t g_kernel_kmod_info;
extern "C" void sheng_battery_static_init(void) __asm__("__GLOBAL__sub_I_ShengBattery.cpp");
#endif
extern "C" void sheng_battery_start(void);
// See ShengBattery.cpp for the meaning of each entry.
extern "C" {volatile int32_t native_battery_stats[16];}

extern "C" void sheng_battery_probe(void) {
    unsigned enabled = 0, adsp = 0;
    if (!PE_parse_boot_argn("battery", &enabled, sizeof enabled)) enabled = PE_parse_boot_argn("adsp", &adsp, sizeof adsp) && adsp == 2;
    if (enabled != 1 || native_battery_stats[0]) return;
#if defined(MUYU_BATTERY_BUILTIN) && MUYU_BATTERY_BUILTIN
    void *handle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if (!handle) {
        native_battery_stats[0] = -10;
        return;
    }
    sheng_battery_static_init();
    if (OSMetaClass::postModLoad(handle)) {
        native_battery_stats[0] = -11;
        return;
    }
#endif
    sheng_battery_start();
}
