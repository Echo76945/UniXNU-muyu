// SPDX-License-Identifier: BSD-2-Clause-Patent
//
// Standalone prelinked member for the read-only Muyu battery service.
// OSRuntimeInitializeCPP runs ShengBattery.o's __mod_init_func constructor
// before OSKext calls this module's start routine.

#include <IOKit/IOService.h>
#include <mach/kmod.h>
#include <pexpert/pexpert.h>

extern "C" void sheng_adsp_probe(void);
extern "C" void sheng_battery_probe(void);

static kern_return_t
muyu_battery_start(kmod_info_t *, void *)
{
    unsigned int adsp = 0;
    unsigned int battery = 0;
    const bool want_adsp = PE_parse_boot_argn("adsp", &adsp, sizeof(adsp)) && adsp;
    const bool want_battery = PE_parse_boot_argn("battery", &battery, sizeof(battery)) && battery;

    if (!want_adsp && !want_battery) {
        return KMOD_RETURN_SUCCESS;
    }

    // sheng_adsp_probe starts the DSP and calls the battery probe itself when
    // adsp=2. Calling the battery probe again is guarded by native_battery_stats.
    sheng_adsp_probe();
    sheng_battery_probe();
    return KMOD_RETURN_SUCCESS;
}

static kern_return_t
muyu_battery_stop(kmod_info_t *, void *)
{
    return KMOD_RETURN_SUCCESS;
}

extern "C" {
alignas(8) kmod_info_t kmod_info = {
    nullptr,
    KMOD_INFO_VERSION,
    -1U,
    {"com.echo.muyu.ShengBattery"},
    {"1.0"},
    -1,
    nullptr,
    0,
    0,
    0,
    muyu_battery_start,
    muyu_battery_stop
};
}
