// SPDX-License-Identifier: BSD-2-Clause-Patent
// Minimal Muyu compatibility header for the backlight service.  The real
// UkeUsbBoard.h also declares Uke's USB functions; this port only needs the
// WCD-bus action type and the shared AppsSmmu lock used by the backlight.
#pragma once
#include <IOKit/IOTypes.h>
#include "AppsSmmuLock.h"

struct GeniI2c;
using UkeWcdBusAction = bool (*)(GeniI2c &, void *);
IOReturn uke_backlight_with_wcd_bus(UkeWcdBusAction action, void *context = nullptr);
