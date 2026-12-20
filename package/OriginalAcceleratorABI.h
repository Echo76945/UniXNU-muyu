// SPDX-License-Identifier: MIT
#pragma once
#include <IOKit/IOService.h>

#if XNU_TARGET_OS_OSX
class IOAccelerator : public IOService {
 OSDeclareAbstractStructors(IOAccelerator)
};
#define NATIVE_ACCELERATOR_BASE IOAccelerator
#else
class IOAcceleratorES : public IOService {
 OSDeclareAbstractStructors(IOAcceleratorES)
};
#define NATIVE_ACCELERATOR_BASE IOAcceleratorES
#endif

static_assert(sizeof(IOService) == 136 && sizeof(NATIVE_ACCELERATOR_BASE) == 136,
              "Qualified original accelerator base extent");
