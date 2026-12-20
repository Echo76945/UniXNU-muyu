// SPDX-License-Identifier: BSD-2-Clause-Patent
// veryu USB bring-up glue: the QcomDwc3 main source expects sm8550_gcc_update32()
// and AppsSmmuLock from the uke board package.  Sm8550 and Cliffs use the same
// GCC update convention: mask bits to clear, then bits to set, in one read/write.
#include <kern/locks.h>

LCK_GRP_DECLARE(muyu_apps_smmu_group, "muyu-apps-smmu");
LCK_MTX_DECLARE(muyu_apps_smmu_mutex, &muyu_apps_smmu_group);

extern "C" bool sm8550_gcc_update32(volatile uint32_t *reg, uint32_t clear, uint32_t set) {
    uint32_t value = *reg;
    value &= ~clear;
    value |= set;
    *reg = value;
    __asm__ volatile("dsb sy" ::: "memory");
    return true;
}
