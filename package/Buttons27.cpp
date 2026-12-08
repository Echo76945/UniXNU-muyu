// SPDX-License-Identifier: BSD-2-Clause-Patent
// Muyu/24A446: PMK8550 Power and RESIN -> original IOHIDEventDriver.
// The initial transport only uses the known PON observer channel; it does
// not enable interrupts or write peripheral/PDC state.
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOWorkLoop.h>
#include <IOKit/hid/IOHIDDevice.h>
#include <IOKit/hid/IOHIDElement.h>
#include <kern/thread.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSIterator.h>
#include <libkern/c++/OSKext.h>
#include <libkern/c++/OSNumber.h>
#include <libkern/c++/OSSerialize.h>
#include <libkern/c++/OSSymbol.h>
#include <libkern/c++/OSUnserialize.h>
#include <libkern/libkern.h>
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

// Keep the proven keyboard application and Consumer report shape for matching.
// Only the sampled Power and Volume Down bits can be set by this driver.
constexpr uint8_t descriptor[] = {
    0x05,0x01,0x09,0x06,0xa1,0x01,0x85,0x01,
    0x05,0x07,0x19,0xe0,0x29,0xe7,0x15,0x00,0x25,0x01,
    0x75,0x01,0x95,0x08,0x81,0x02,0x75,0x08,0x95,0x01,0x81,0x03,
    0x19,0x00,0x29,0x65,0x15,0x00,0x25,0x65,0x75,0x08,0x95,0x06,0x81,0x00,
    0x85,0x02,0x05,0x0c,0x09,0x40,0x09,0x30,0x09,0xe9,0x09,0xea,0x15,0x00,0x25,0x01,
    0x75,0x01,0x95,0x04,0x81,0x02,0x75,0x04,0x95,0x01,0x81,0x03,0xc0,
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
Stat interfaceOpen{-1}, elementsSeen{}, elementMask{}, elementPowerEdges{}, elementDownEdges{}, elementSamples{}, badElements{};
Stat openClients{-1}, openBackboard{-1}, sampledQueues{}, sampledBackboardQueues{};
Stat enqueued{}, dropped{}, bEnqueued{}, bDropped{}, bHead{-1}, bTail{-1};

IOMemoryMap *mapWindow(uint64_t address, uint64_t size) {
    IODeviceMemory *memory = IODeviceMemory::withRange(address, size);
    IOMemoryMap *map = memory ? memory->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;
    OSSafeReleaseNULL(memory);
    return map;
}
volatile uint32_t *registers(IOMemoryMap *map) {
    return map ? reinterpret_cast<volatile uint32_t *>(map->getVirtualAddress()) : nullptr;
}

IOService *copyEventDriver(IORegistryEntry *entry, unsigned depth) {
    if (!depth) return nullptr;
    OSIterator *children = entry->getChildIterator(gIOServicePlane);
    if (!children) return nullptr;
    IOService *found = nullptr;
    while (OSObject *child = children->getNextObject()) {
        auto *reg = OSDynamicCast(IORegistryEntry, child);
        if (!reg) continue;
        auto *svc = OSDynamicCast(IOService, reg);
        if (svc && !svc->isInactive() && svc->metaCast("IOHIDEventDriver")) {
            svc->retain();
            found = svc;
        } else found = copyEventDriver(reg, depth - 1);
        if (found) break;
    }
    children->release();
    return found;
}

// IOHIDEventDriver publishes the exact elements in its keyboard report loop.
// Read only from this board's service, on the device workloop after handleReport.
void sampleElements(IOService *driver, unsigned expected) {
    OSObject *property = driver->copyProperty("Keyboard");
    const auto *keyboard = OSDynamicCast(OSDictionary, property);
    const auto *elements = keyboard ? OSDynamicCast(OSArray, keyboard->getObject("Elements")) : nullptr;
    unsigned seen = 0, values = 0;
    for (unsigned i = 0; elements && i < elements->getCount(); ++i) {
        OSObject *obj = elements->getObject(i);
        auto *element = obj ? static_cast<IOHIDElement *>(obj->metaCast("IOHIDElement")) : nullptr;
        if (!element || element->getReportID() != 2 || element->getUsagePage() != 0x0c) continue;
        const unsigned usage = element->getUsage();
        const unsigned bit = usage == 0x30 ? 2 : usage == 0xea ? 8 : 0;
        seen |= bit;
        if (bit && element->getValue()) values |= bit;
    }
    OSSafeReleaseNULL(property);
    const unsigned previous = static_cast<unsigned>(elementMask.get());
    const unsigned changes = (previous ^ values) & seen;
    if (changes & 2) elementPowerEdges.add();
    if (changes & 8) elementDownEdges.add();
    elementMask.set(values);
    elementsSeen.set(seen);
    elementSamples.add();
    if (seen != 0x0a || values != expected) badElements.add();
}

unsigned queueNumber(const OSDictionary *dict, const char *key) {
    const auto *number = dict ? OSDynamicCast(OSNumber, dict->getObject(key)) : nullptr;
    return number ? number->unsigned32BitValue() : 0;
}

void sampleClients(IOService *driver) {
    auto *provider = driver->getProvider();
    interfaceOpen.set(provider && provider->metaCast("IOHIDInterface") ? provider->isOpen(driver) : -1);
    OSIterator *iter = driver->getClientIterator();
    if (!iter) return;
    int clients = 0, backboard = 0, queues = 0, bQueues = 0, head = -1, tail = -1;
    unsigned count = 0, loss = 0, bCount = 0, bLoss = 0;
    while (OSObject *obj = iter->getNextObject()) {
        auto *client = OSDynamicCast(IOService, obj);
        if (!client || client->isInactive() || !driver->isOpen(client)) continue;
        ++clients;
        OSObject *creator = client->copyProperty("IOUserClientCreator");
        const auto *name = OSDynamicCast(OSString, creator);
        const char *text = name ? name->getCStringNoCopy() : nullptr;
        const char *separator = text ? strchr(text, ',') : nullptr;
        const char *process = separator && separator[1] == ' ' ? separator + 2 : text;
        const bool isBackboard = process && !strcmp(process, "backboardd");
        OSSafeReleaseNULL(creator);
        if (isBackboard) ++backboard;

        // Inspect only the original HID event user client's published diagnostics.
        // This does not open a client, subscribe to events, or change a queue.
        if (!client->metaCast("IOHIDEventServiceUserClient")) continue;
        OSObject *debug = client->copyProperty("DebugState");
        OSSerialize *xml = debug ? OSSerialize::withCapacity(1024) : nullptr;
        if (xml && debug->serialize(xml) && xml->getLength() <= 4096) {
            OSObject *decoded = OSUnserializeXML(xml->text(), xml->getLength());
            const auto *dict = OSDynamicCast(OSDictionary, decoded);
            const auto *queue = dict ? OSDynamicCast(OSDictionary, dict->getObject("EventQueue")) : nullptr;
            if (queue) {
                ++queues;
                const unsigned n = queueNumber(dict, "EnqueueEventCount"), d = queueNumber(dict, "DroppedEventCount");
                count += n;
                loss += d;
                if (isBackboard) {
                    ++bQueues;
                    bCount += n;
                    bLoss += d;
                    head = queueNumber(queue, "head");
                    tail = queueNumber(queue, "tail");
                }
            }
            OSSafeReleaseNULL(decoded);
        }
        OSSafeReleaseNULL(xml);
        OSSafeReleaseNULL(debug);
    }
    iter->release();
    openClients.set(clients);
    openBackboard.set(backboard);
    sampledQueues.set(queues);
    sampledBackboardQueues.set(bQueues);
    enqueued.set(count);
    dropped.set(loss);
    bEnqueued.set(bCount);
    bDropped.set(bLoss);
    bHead.set(bQueues == 1 ? head : -1);
    bTail.set(bQueues == 1 ? tail : -1);
}
} // namespace

class MuyuButtonsHID : public IOHIDDevice {
    OSDeclareDefaultStructors(MuyuButtonsHID)
    IOWorkLoop *loop = nullptr;
    static IOReturn send(OSObject *owner, void *bits, void *observer, void *, void *) {
        auto *self = static_cast<MuyuButtonsHID *>(owner);
        const uint8_t report[] = {2, static_cast<uint8_t>(reinterpret_cast<uintptr_t>(bits) & 0x0a)};
        auto *buffer = IOBufferMemoryDescriptor::withBytes(report, sizeof(report), kIODirectionNone);
        const IOReturn result = buffer ? self->handleReport(buffer, kIOHIDReportTypeInput, 0) : kIOReturnNoMemory;
        OSSafeReleaseNULL(buffer);
        if (observer && result == kIOReturnSuccess)
            sampleElements(static_cast<IOService *>(observer), report[1]);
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
    IOReturn submit(uint8_t bits, IOService *observer) {
        return loop->runAction(send, this, reinterpret_cast<void *>(uintptr_t(bits)), observer);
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
    IOService *driver = nullptr;
    unsigned matchDelay = 0, submitDelay = 0, observeDelay = 0, consecutiveErrors = 0;
    for (;;) {
        uint8_t rt = 0;
        const int rc = br_read8(obs, &arb, pon, kRtSts, &rt);
        readCode.set(rc);
        if (rc) {
            readErrors.add();
            if (++consecutiveErrors == 16) {
                // Give the event driver one chance to release any delivered key.
                if (device && delivered) {
                    submitCode.set(device->submit(0, driver));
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
            if (driver && driver->isInactive()) {
                OSSafeReleaseNULL(driver);
                matched.set(0);
                interfaceOpen.set(-1);
                openClients.set(-1);
                openBackboard.set(-1);
                sampledQueues.set(0);
                sampledBackboardQueues.set(0);
                enqueued.set(0);
                dropped.set(0);
                bEnqueued.set(0);
                bDropped.set(0);
                bHead.set(-1);
                bTail.set(-1);
                delivered = 0;
                elementMask.set(0);
                elementsSeen.set(0);
            }
            if (!driver && !matchDelay) {
                driver = copyEventDriver(device, 4);
                matched.set(driver != nullptr);
                observeDelay = 0;
                matchDelay = 17;
            }
            if (matchDelay) --matchDelay;
            if (submitDelay) --submitDelay;
            if (!rc && driver && !submitDelay && delivered != debounce.stable) {
                const IOReturn result = device->submit(debounce.stable, driver);
                submitCode.set(result);
                submits.add();
                if (result == kIOReturnSuccess) { delivered = debounce.stable; submitOk.add(); }
                else submitDelay = 17;
            }
            // The queue snapshot is not taken under the device workloop gate.
            if (observeDelay) --observeDelay;
            if (driver && !observeDelay) { sampleClients(driver); observeDelay = 67; }
        }
        IOSleep(kPollMs);
    }
    OSSafeReleaseNULL(driver);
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
    case 3:
        snprintf(row, capacity, "BUTTON ELEMENTS if-open=%d seen=%x bits=%x power=%d down=%d read=%d mismatch=%d",
                 interfaceOpen.get(), unsigned(elementsSeen.get()), unsigned(elementMask.get()), elementPowerEdges.get(),
                 elementDownEdges.get(), elementSamples.get(), badElements.get());
        break;
    case 4:
        snprintf(row, capacity, "BUTTON CLIENTS open=%d backboard=%d queues=%d/%d enq=%u drop=%u",
                 openClients.get(), openBackboard.get(), sampledBackboardQueues.get(), sampledQueues.get(),
                 unsigned(enqueued.get()), unsigned(dropped.get()));
        break;
    case 5:
        snprintf(row, capacity, "BUTTON BACKBOARD enq=%u drop=%u head=%d tail=%d",
                 unsigned(bEnqueued.get()), unsigned(bDropped.get()), bHead.get(), bTail.get());
        break;
    default: return false;
    }
    return true;
}
