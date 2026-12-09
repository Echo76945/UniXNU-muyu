// SPDX-License-Identifier: BSD-2-Clause-Patent
// Muyu/24A446: PMK8550 Power and RESIN -> original IOHIDEventDriver.
// The initial transport only uses the known PON observer channel; it does
// not enable interrupts or write peripheral/PDC state.
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOWorkLoop.h>
#include <IOKit/hid/IOHIDDevice.h>
#include <kern/thread.h>
#include <libkern/c++/OSIterator.h>
#include <libkern/c++/OSKext.h>
#include <libkern/c++/OSSymbol.h>
#include <mach/kmod.h>
#include <pexpert/pexpert.h>
#include "Buttons27Core.h"
#include "BootResetCore.h"

extern "C" kmod_info_t g_kernel_kmod_info;
extern "C" kern_return_t OSKextLoadKextWithIdentifier(const char *);
extern "C" void thread_terminate_self(void);
extern "C" void muyu_buttons27_static_init(void) __asm__("__GLOBAL__sub_I_Buttons27.cpp");

namespace {
constexpr uint64_t kCore = 0xc400000, kCnfg = 0xc42d000, kObserver = 0xc440000;
constexpr uint32_t kPonPpid = 0x013, kRtSts = 0x10;
constexpr int kPollMs = 15;
constexpr unsigned kHidDeviceSize = 0xd0;
static_assert(sizeof(IOHIDDevice) == kHidDeviceSize, "24A446 IOHIDDevice instance extent");

// The original 24A446 "HID Buttons" personality matches Telephony/Phone.
// The collection identifies the device; its two inputs are Consumer usages.
// With a single unnumbered input report there is no leading report ID byte.
constexpr uint8_t descriptor[] = {
    0x05,0x0b,0x09,0x01,0xa1,0x01,                 // Telephony/Phone application
    0x05,0x0c,0x15,0x00,0x25,0x01,0x75,0x01,0x95,0x01,
    0x81,0x03,0x09,0x30,0x81,0x02,                 // bit 0 constant, bit 1 Power
    0x81,0x03,0x09,0xea,0x81,0x02,                 // bit 2 constant, bit 3 Volume Down
    0x95,0x04,0x81,0x03,0xc0,                      // bits 4–7 constant
};

struct Stat {
    int32_t value;
    void set(int32_t v) { __atomic_store_n(&value, v, __ATOMIC_RELAXED); }
    int32_t get() const { return __atomic_load_n(&value, __ATOMIC_RELAXED); }
    void add() { __atomic_add_fetch(&value, 1, __ATOMIC_RELAXED); }
};
Stat hardware{}, version{}, apid{-1}, reads{}, readErrors{}, readCode{-1}, raw{}, stable{};
Stat powerEdges{}, downEdges{}, hid{}, familyCode{-1}, driverCode{-1}, metaCode{-1}, matched{};
Stat submits{}, submitOk{}, submitCode{-1};

IOMemoryMap *mapWindow(uint64_t address, uint64_t size) {
    IODeviceMemory *memory = IODeviceMemory::withRange(address, size);
    IOMemoryMap *map = memory ? memory->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;
    OSSafeReleaseNULL(memory);
    return map;
}
volatile uint32_t *registers(IOMemoryMap *map) {
    return map ? reinterpret_cast<volatile uint32_t *>(map->getVirtualAddress()) : nullptr;
}

bool eventDriverMatched(IORegistryEntry *entry, unsigned depth) {
    if (!depth) return false;
    OSIterator *children = entry->getChildIterator(gIOServicePlane);
    if (!children) return false;
    bool found = false;
    while (OSObject *child = children->getNextObject()) {
        auto *reg = OSDynamicCast(IORegistryEntry, child);
        if (reg && (reg->metaCast("IOHIDEventDriver") || eventDriverMatched(reg, depth - 1))) {
            found = true;
            break;
        }
    }
    children->release();
    return found;
}
} // namespace

class MuyuButtonsHID : public IOHIDDevice {
    OSDeclareDefaultStructors(MuyuButtonsHID)
    IOWorkLoop *loop = nullptr;
    static IOReturn send(OSObject *owner, void *bits, void *, void *, void *) {
        auto *self = static_cast<MuyuButtonsHID *>(owner);
        const uint8_t report[] = {static_cast<uint8_t>(reinterpret_cast<uintptr_t>(bits) & 0x0a)};
        auto *buffer = IOBufferMemoryDescriptor::withBytes(report, sizeof(report), kIODirectionNone);
        const IOReturn result = buffer ? self->handleReport(buffer, kIOHIDReportTypeInput, 0) : kIOReturnNoMemory;
        OSSafeReleaseNULL(buffer);
        return result;
    }
public:
    IOWorkLoop *getWorkLoop() const override { return loop; }
    OSString *newTransportString() const override { return OSString::withCString("SPMI"); }
    OSString *newProductString() const override { return OSString::withCString("Muyu physical buttons"); }
    IOReturn newReportDescriptor(IOMemoryDescriptor **out) const override {
        if (!out) return kIOReturnBadArgument;
        *out = IOBufferMemoryDescriptor::withBytes(descriptor, sizeof(descriptor), kIODirectionNone);
        return *out ? kIOReturnSuccess : kIOReturnNoMemory;
    }
    bool start(IOService *provider) override {
        loop = IOWorkLoop::workLoop();
        return loop && setProperty("HIDDefaultBehavior", true) && IOHIDDevice::start(provider);
    }
    void free() override { OSSafeReleaseNULL(loop); IOHIDDevice::free(); }
    IOReturn submit(uint8_t bits) {
        return loop->runAction(send, this, reinterpret_cast<void *>(uintptr_t(bits)));
    }
};
OSDefineMetaClassAndStructors(MuyuButtonsHID, IOHIDDevice)

namespace {
MuyuButtonsHID *startHid() {
    hid.set(1);
    familyCode.set(OSKextLoadKextWithIdentifier("com.apple.iokit.IOHIDFamily"));
    if (familyCode.get()) { hid.set(-1); return nullptr; }
    driverCode.set(OSKext::loadKextWithIdentifier("com.apple.iokit.IOHIDEventDriver", true, false,
                                                kOSKextExcludeNone, kOSKextExcludeNone, nullptr));
    if (driverCode.get()) { hid.set(-2); return nullptr; }
    const OSSymbol *name = OSSymbol::withCString("IOHIDDevice");
    const OSMetaClass *meta = name ? OSMetaClass::getMetaClassWithName(name) : nullptr;
    OSSafeReleaseNULL(name);
    if (!meta || meta->getClassSize() != kHidDeviceSize) { hid.set(-3); return nullptr; }
    OSDictionary *match = IOService::serviceMatching("IOHIDResource");
    IOService *resource = match ? IOService::waitForMatchingService(match, 5000000000ULL) : nullptr;
    OSSafeReleaseNULL(match);
    if (!resource) { hid.set(-4); return nullptr; }
    void *handle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if (handle) {
        muyu_buttons27_static_init();
        metaCode.set(OSMetaClass::postModLoad(handle));
    }
    if (!handle || metaCode.get()) { resource->release(); hid.set(-5); return nullptr; }

    auto *device = new MuyuButtonsHID;
    const bool initialized = device && device->init();
    const bool attached = initialized && device->attach(resource);
    const bool started = attached && device->start(resource);
    if (!started) {
        if (attached) device->detach(resource);
        OSSafeReleaseNULL(device);
        hid.set(!initialized ? -6 : !attached ? -7 : -8);
    } else {
        hid.set(2);
    }
    resource->release();
    return device;
}

IOMemoryMap *findObserver(br_arbiter &arb, int &pon) {
    auto *core = mapWindow(kCore, 0x3000);
    auto *cnfg = mapWindow(kCnfg, 0x4000);
    auto *coreReg = registers(core);
    auto *cnfgReg = registers(cnfg);
    IOMemoryMap *observer = nullptr;
    if (!coreReg || !cnfgReg) {
        hardware.set(-1);
    } else {
        const uint32_t hwVersion = coreReg[0];
        const uint32_t count = coreReg[BR_FEATURES / 4] & BR_FEATURES_APIDS_MASK;
        version.set(static_cast<int32_t>(hwVersion));
        if (hwVersion < BR_VERSION_V7_MIN || hwVersion >= BR_VERSION_V8_MIN || !count || count > 1024) {
            hardware.set(-2);
        } else {
            for (uint32_t i = 0; i < count; ++i) {
                const uint32_t map = coreReg[(BR_APID_MAP + i * 4) / 4];
                if (((map >> 8) & 0xfff) == kPonPpid && (map & (1u << 24)) && (cnfgReg[i] & 7u) == arb.ee) {
                    pon = static_cast<int>(i);
                    break;
                }
            }
            apid.set(pon);
            if (pon < 0) hardware.set(-3);
            else {
                observer = mapWindow(kObserver, (pon + 1) * BR_OBS_APID_STRIDE);
                hardware.set(registers(observer) ? 2 : -4);
            }
        }
    }
    OSSafeReleaseNULL(cnfg);
    OSSafeReleaseNULL(core);
    return observer;
}

void runButtons() {
    auto *device = startHid();
    br_arbiter arb{}; // APPS EE 0, read-only observer
    int pon = -1;
    auto *map = findObserver(arb, pon);
    auto *obs = registers(map);
    if (!obs) { OSSafeReleaseNULL(map); return; }
    MuyuButtonDebounce debounce;
    uint8_t delivered = 0;
    unsigned matchDelay = 0, submitDelay = 0, consecutiveErrors = 0;
    for (;;) {
        uint8_t rt = 0;
        const int rc = br_read8(obs, &arb, pon, kRtSts, &rt);
        readCode.set(rc);
        if (rc) {
            readErrors.add();
            if (++consecutiveErrors == 16) {
                // Give the event driver one chance to release any delivered key.
                if (device && delivered) {
                    submitCode.set(device->submit(0));
                    submits.add();
                    if (!submitCode.get()) submitOk.add();
                }
                hardware.set(-5);
                break;
            }
        } else {
            consecutiveErrors = 0;
            reads.add();
            raw.set(rt);
        }
        const uint8_t previous = debounce.stable;
        if (debounce.update(rc == 0, muyuPonButtons(rt))) {
            stable.set(debounce.stable);
            if ((previous ^ debounce.stable) & 2) powerEdges.add();
            if ((previous ^ debounce.stable) & 8) downEdges.add();
        }
        if (device) {
            if (!matched.get() && !matchDelay) {
                matched.set(eventDriverMatched(device, 4));
                matchDelay = 17;
            }
            if (matchDelay) --matchDelay;
            if (submitDelay) --submitDelay;
            if (!rc && matched.get() && !submitDelay && delivered != debounce.stable) {
                const IOReturn result = device->submit(debounce.stable);
                submitCode.set(result);
                submits.add();
                if (result == kIOReturnSuccess) { delivered = debounce.stable; submitOk.add(); }
                else submitDelay = 17;
            }
        }
        IOSleep(kPollMs);
    }
    OSSafeReleaseNULL(map);
    // A started HID device remains registered for this boot.
}

void buttonsWorker(void *, wait_result_t) {
    runButtons();
    thread_terminate_self();
}
} // namespace

extern "C" void muyu_buttons27_start() {
    unsigned enabled = 0;
    if (!PE_parse_boot_argn("muyu-buttons", &enabled, sizeof(enabled)) || enabled != 1 || hardware.get()) return;
    hardware.set(1);
    thread_t worker = nullptr;
    if (kernel_thread_start(buttonsWorker, nullptr, &worker) == KERN_SUCCESS) thread_deallocate(worker);
    else hardware.set(-6);
}

extern "C" bool muyu_buttons27_status(char *row, size_t capacity, unsigned line) {
    if (!hardware.get()) return false;
    switch (line) {
    case 0:
        snprintf(row, capacity, "BUTTON PON st=%d ver=%x apid=%d read=%d err=%d/%d rt=%02x mask=%x",
                 hardware.get(), unsigned(version.get()), apid.get(), reads.get(), readErrors.get(),
                 readCode.get(), unsigned(raw.get()), unsigned(stable.get()));
        break;
    case 1:
        snprintf(row, capacity, "BUTTON HID st=%d load=%x/%x meta=%x match=%d",
                 hid.get(), unsigned(familyCode.get()), unsigned(driverCode.get()), unsigned(metaCode.get()), matched.get());
        break;
    case 2:
        snprintf(row, capacity, "BUTTON EVENTS power=%d vol-down=%d reports=%d/%d last=%08x",
                 powerEdges.get(), downEdges.get(), submitOk.get(), submits.get(), unsigned(submitCode.get()));
        break;
    default: return false;
    }
    return true;
}
