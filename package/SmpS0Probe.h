// SPDX-License-Identifier: MIT
#ifndef MUYU_SMP_S0_PROBE_H
#define MUYU_SMP_S0_PROBE_H

#include <stdint.h>

struct muyu_s0_cpu_snapshot {
    int boot_cpu, current_cpu;
    uint32_t online, armcpu_registered, gic_ready, smp_requested, secondary_started;
    uint32_t cpu_context_valid, timer_on_boot_cpu, irq_phase, longest_drain;
    uint64_t mpidr, vbar, ttbr1, cpu_data, irq_stack_top, exception_stack_top;
    uint64_t daif, cntvct, cntfrq, cntv_ctl, cntv_cval;
    uint64_t long_drains, unhandled_spi, ipi_sent, ipi_received;
};

#ifdef __cplusplus
extern "C" {
#endif
void muyu_s0_cpu_sample(struct muyu_s0_cpu_snapshot *out);
#ifdef __cplusplus
}

struct MuyuS0Window {
    static constexpr uint64_t sampleDelayNs = 180000000000ULL;
    static constexpr uint64_t firstNoticeNs = 2000000000ULL;
    static constexpr uint64_t resultWindowNs = 12000000000ULL;
    static constexpr unsigned maxFirstPaints = 8;
    static constexpr unsigned maxPaints = 48;
    enum Action { Wait, FirstAndPaint, PaintFirst, LastAndPaint, Paint, Done };

    uint64_t first = 0, last = 0;
    unsigned firstPaintsLeft = 0, paints = 0;

    static bool afterIdle(uint64_t start, uint64_t now) {
        return start && now >= start && now - start >= sampleDelayNs;
    }

    Action frame(uint64_t now, uint64_t touch) {
        if (!now) return Wait;
        if (!first) {
            first = now;
            firstPaintsLeft = maxFirstPaints - 1;
            return FirstAndPaint;
        }
        if (!last) {
            if (touch <= now && afterIdle(first, touch)) {
                last = now;
                paints = 1;
                return LastAndPaint;
            }
            if (!firstPaintsLeft || now < first) return Wait;
            if (now - first >= firstNoticeNs) {
                firstPaintsLeft = 0;
                return Wait;
            }
            --firstPaintsLeft;
            return PaintFirst;
        }
        if (now < last || now - last >= resultWindowNs || paints >= maxPaints) return Done;
        ++paints;
        return Paint;
    }
};
#endif
#endif
