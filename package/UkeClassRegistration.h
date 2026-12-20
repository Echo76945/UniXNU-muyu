/* SPDX-License-Identifier: MIT */
#pragma once
#include <libkern/c++/OSMetaClass.h>

// Muyu 27 line: the source kernel does not expose Uke's deferred-class
// helpers.  Use the standard module registration path that the other Muyu
// custom classes (Buttons27, KeyStoreProbe, GpuPowerProbe, ...) use too.
static inline void *ukeClassBegin(const char *identifier) {
    return OSMetaClass::preModLoad(identifier);
}
static inline OSReturn ukeClassEnd(void *handle) {
    return OSMetaClass::postModLoad(handle);
}
