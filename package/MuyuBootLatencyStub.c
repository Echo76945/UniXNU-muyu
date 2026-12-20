/* SPDX-License-Identifier: BSD-2-Clause-Patent
 *
 * The uke GpuPowerProbe/window trace calls the boot-latency hooks.  The full
 * uke implementation needs three XNU user-fault/unnest/exit hooks that this
 * 27 line does not carry.  Keep the API so GpuPowerProbe links and its
 * sheng-gpu-trace paths stay inert until the core patch is ported.
 */
#include <stdint.h>
#include "BootLatencyTrace.h"

void boot_latency_record(uint32_t kind, uint64_t a, uint64_t b, uint64_t c,
                         uint64_t d, uint64_t e, uint64_t f)
{
    (void)kind; (void)a; (void)b; (void)c; (void)d; (void)e; (void)f;
}

void boot_latency_start(void)
{
}

int boot_latency_enabled(void)
{
    return 0;
}

void boot_latency_fault_drain(void)
{
}

void boot_latency_waiter(int pid, uint64_t tid, unsigned state, uint64_t wait,
                         unsigned switches, int peer, unsigned peer_code,
                         unsigned error, const uint64_t frames[12],
                         const uint64_t kernel[12])
{
    (void)pid; (void)tid; (void)state; (void)wait; (void)switches;
    (void)peer; (void)peer_code; (void)error; (void)frames; (void)kernel;
}

uint32_t boot_latency_snapshot(void *out, uint32_t bytes)
{
    (void)out; (void)bytes;
    return 0;
}
