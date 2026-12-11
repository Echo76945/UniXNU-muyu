// SPDX-License-Identifier: MIT
// Read only the native XNU CPU structures and counters already kept by ArmCpu.
#include <kern/thread.h>
#include <kern/timer_queue.h>
#include <arm/cpu_data.h>
#include <arm/cpu_data_internal.h>
#include <machine/machine_routines.h>
#include "SmpS0Probe.h"

extern volatile uint32_t armcpu_registered, armcpu_gic_ready;
extern volatile uint32_t armcpu_smp_requested, armcpu_smp_running, armcpu_core_timer[8];
extern volatile uint32_t armcpu_irq_phase, armcpu_irq_drain_most;
extern volatile uint64_t armcpu_irq_long_drains, armcpu_spi_unhandled, armcpu_ipi_sent, armcpu_ipi_interrupts;

#define S0_COUNTER(name) __atomic_load_n(&(name), __ATOMIC_RELAXED)
#define S0_REG(reg, dest) __asm__ volatile("mrs %0, " #reg : "=r" (dest))

__attribute__((noinline)) void
muyu_s0_cpu_sample(struct muyu_s0_cpu_snapshot *out)
{
    out->boot_cpu = ml_get_boot_cpu_number();
    out->current_cpu = cpu_number();
    out->online = S0_COUNTER(processor_avail_count);
    out->armcpu_registered = S0_COUNTER(armcpu_registered);
    out->gic_ready = S0_COUNTER(armcpu_gic_ready);
    out->smp_requested = S0_COUNTER(armcpu_smp_requested);
    out->secondary_started = S0_COUNTER(armcpu_smp_running);
    out->irq_phase = S0_COUNTER(armcpu_irq_phase);
    out->longest_drain = S0_COUNTER(armcpu_irq_drain_most);
    out->long_drains = S0_COUNTER(armcpu_irq_long_drains);
    out->unhandled_spi = S0_COUNTER(armcpu_spi_unhandled);
    out->ipi_sent = S0_COUNTER(armcpu_ipi_sent);
    out->ipi_received = S0_COUNTER(armcpu_ipi_interrupts);
    out->cpu_context_valid = 0;
    if (out->online != 1 || out->smp_requested || out->secondary_started ||
        out->current_cpu != out->boot_cpu || out->boot_cpu < 0 || out->boot_cpu >= 8) return;

    const cpu_data_t *boot = cpu_datap(out->boot_cpu);
    if (!boot || boot->cpu_number != out->boot_cpu || !boot->intstack_top || !boot->excepstack_top) return;
    out->cpu_data = (uintptr_t)boot;
    out->irq_stack_top = boot->intstack_top;
    out->exception_stack_top = boot->excepstack_top;
    out->timer_on_boot_cpu = S0_COUNTER(armcpu_core_timer[out->boot_cpu]);
    S0_REG(mpidr_el1, out->mpidr);
    S0_REG(vbar_el1, out->vbar);
    S0_REG(ttbr1_el1, out->ttbr1);
    S0_REG(daif, out->daif);
    S0_REG(cntfrq_el0, out->cntfrq);
    S0_REG(cntv_ctl_el0, out->cntv_ctl);
    S0_REG(cntv_cval_el0, out->cntv_cval);
    __asm__ volatile("isb" ::: "memory");
    S0_REG(cntvct_el0, out->cntvct);
    out->cpu_context_valid = 1;
}
