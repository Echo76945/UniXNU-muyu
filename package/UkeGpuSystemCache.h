/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#ifndef UKE_GPU_SYSTEM_CACHE_H
#define UKE_GPU_SYSTEM_CACHE_H
#include "Sm7675Llcc.h"
/* Muyu DTB: cache-controller@25000000, qcom,cliffs-llcc + qcom,llcc-v50,
 * reg 0x25000000/0x800000 and 0x25800000/0x200000.  The Cliffs llcc data
 * is GPU9/3096KiB fixed=0, GPUHTW11/512KiB fixed=1 (SM8550/SM8635 values;
 * do not use SM7675's qcom,cliffs7-llcc policy: 3200/256KiB). */
static constexpr uint64_t UkeLlccBase=0x25000000,UkeLlccBroadcast=0x25800000;
static constexpr uint32_t UkeLlccBytes=0x800000,UkeLlccBroadcastBytes=0x200000;
static constexpr unsigned UkeLlccDefaultMode=2;
static constexpr Sm7675LlccPolicy UkeLlccPolicy{{9,3096,0},{11,512,1}};
#endif
