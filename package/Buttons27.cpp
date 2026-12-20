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
#include <libkern/c++/OSArray.h>
#include <libkern/c++/OSBoolean.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSIterator.h>
#include <libkern/c++/OSKext.h>
#include <libkern/c++/OSNumber.h>
#include <libkern/c++/OSSerialize.h>
#include <libkern/c++/OSString.h>
#include <libkern/c++/OSSymbol.h>
#include <libkern/c++/OSUnserialize.h>
#include <libkern/libkern.h>
#include <mach/kmod.h>
#include <pexpert/pexpert.h>
#include "Buttons27Core.h"
#include "BootResetCore.h"
#include "Touch27Report.h"
#include "Touch27Latency.h"
#include "NvtTouchCore.h"
#include "NvtProtocol.h"

extern "C" kmod_info_t g_kernel_kmod_info;
extern "C" kern_return_t OSKextLoadKextWithIdentifier(const char *);
extern "C" void thread_terminate_self(void);
extern "C" void muyu_buttons27_static_init(void) __asm__("__GLOBAL__sub_I_Buttons27.cpp");
extern "C" void muyu_novatek27_static_init(void) __asm__("__GLOBAL__sub_I_NativeNovatekTouch.cpp");
extern "C" IOService *native_novatek_touch_start(void);
extern "C" unsigned muyu_touch27_display_frames(void);
// Qualified calls bound to the reviewed 24A446 kernel, without replacing a vtable.
using TouchEventAction = void (*)(OSObject *, OSObject *, void *, OSObject *, IOOptionBits);
extern "C" bool muyu_touch_event_open(IOService *, IOService *, IOOptionBits, void *, TouchEventAction);
extern "C" unsigned muyu_touch_event_type(OSObject *);

namespace {
constexpr uint64_t kCore = 0xc400000, kCnfg = 0xc42d000, kObserver = 0xc440000;
constexpr uint32_t kPonPpid = 0x013, kGpioPpid = 0x18d, kRtSts = 0x10;
constexpr int kPollMs = 15;
constexpr uint8_t kReportVolumeUp = 1u << 2;
constexpr unsigned kHidDeviceSize = 0xd0;
static_assert(sizeof(IOHIDDevice) == kHidDeviceSize, "24A446 IOHIDDevice instance extent");

// The 17-line button path used a Keyboard Application collection with
// consumer usages in report 2 (Menu/Power/Volume Increment/Volume Decrement).
// This is the generic keyboard personality that iPadOS's HID event stack
// routes to media volume, unlike a Telephony/Phone collection.
constexpr uint8_t descriptor[] = {
    0x05,0x01,0x09,0x06,0xa1,0x01,0x85,0x01,
    0x05,0x07,0x19,0xe0,0x29,0xe7,0x15,0x00,0x25,0x01,
    0x75,0x01,0x95,0x08,0x81,0x02,
    0x75,0x08,0x95,0x01,0x81,0x03,
    0x19,0x00,0x29,0x65,0x15,0x00,0x25,0x65,
    0x75,0x08,0x95,0x06,0x81,0x00,
    0x85,0x02,0x05,0x0c,0x09,0x40,0x09,0x30,0x09,0xe9,0x09,0xea,0x15,0x00,0x25,0x01,
    0x75,0x01,0x95,0x04,0x81,0x02,
    0x75,0x04,0x95,0x01,0x81,0x03,0xc0
};

struct Stat {
    int32_t value;
    void set(int32_t v) { __atomic_store_n(&value, v, __ATOMIC_RELAXED); }
    int32_t get() const { return __atomic_load_n(&value, __ATOMIC_RELAXED); }
    void add() { __atomic_add_fetch(&value, 1, __ATOMIC_RELAXED); }
    void complete() { __atomic_add_fetch(&value, 1, __ATOMIC_RELEASE); }
    unsigned completed() const { return unsigned(__atomic_load_n(&value, __ATOMIC_ACQUIRE)); }
};
Stat hardware{}, version{}, apid{-1}, reads{}, readErrors{}, readCode{-1}, raw{}, stable{};
Stat powerEdges{}, downEdges{}, hid{}, familyCode{-1}, driverCode{-1}, metaCode{-1}, matched{};
Stat submits{}, submitOk{}, submitCode{-1};
Stat touchStage{}, frames{}, spiErrors{}, idHi{}, idLo{}, rawX{}, rawY{}, contacts{};
Stat touchHid{}, touchMatch{}, touchSent{}, touchOk{}, touchResult{}, downs{}, moves{}, ups{};
Stat pollCount{}, badHeaders{}, repeats{}, otherTypes{}, badReads{}, peekCounter{}, peekType{};
Stat baselineReady{}, baselineSamples{}, baselineType{}, contactFrames{};
Stat pointReads{}, pointEmpty{}, pointInvalid{}, pointErrors{};
Stat pointBegin{}, touchSubmitBegin{}, touchSubmitDone{};
Stat touchServiceUsage{}, touchInterfaceUsage{}, touchServiceFlags{};
Stat touchInterfaceOpen{-1}, touchTransducers{-1}, touchCollection{-1};
Stat touchObserver{-1}, touchEvents{}, touchDigitizerEvents{};
Stat touchClients{-1}, touchBackboardClients{-1}, touchBackboardQueues{-1};
Stat touchBackboardEnqueue{}, touchBackboardDrop{}, touchBackboardHead{-1}, touchBackboardTail{-1};
Stat touchDeliveryDone{};

void observeTouchEvent(OSObject *, OSObject *sender, void *context, OSObject *event, IOOptionBits) {
    if (sender != context || !event || !event->metaCast("IOHIDEvent")) return;
    touchEvents.add();
    constexpr unsigned kDigitizerEvent = 11; // IOHIDEventTypes.h
    if (muyu_touch_event_type(event) == kDigitizerEvent) touchDigitizerEvents.add();
}

IOMemoryMap *mapWindow(uint64_t address, uint64_t size) {
    IODeviceMemory *memory = IODeviceMemory::withRange(address, size);
    IOMemoryMap *map = memory ? memory->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;
    OSSafeReleaseNULL(memory);
    return map;
}
volatile uint32_t *registers(IOMemoryMap *map) {
    return map ? reinterpret_cast<volatile uint32_t *>(map->getVirtualAddress()) : nullptr;
}

IOService *copyEventDriver(IORegistryEntry *entry, unsigned depth, bool registered = false) {
    if (!depth) return nullptr;
    OSIterator *children = entry->getChildIterator(gIOServicePlane);
    if (!children) return nullptr;
    IOService *found = nullptr;
    while (OSObject *child = children->getNextObject()) {
        auto *reg = OSDynamicCast(IORegistryEntry, child);
        if (!reg) continue;
        if (auto *driver = OSDynamicCast(IOService, reg)) {
            if (!driver->isInactive() && driver->metaCast("IOHIDEventDriver") &&
                (!registered || (driver->getState() & kIOServiceRegisteredState))) {
                driver->retain();
                found = driver;
                break;
            }
        }
        found = copyEventDriver(reg, depth - 1, registered);
        if (found) break;
    }
    children->release();
    return found;
}

unsigned registryNumber(IORegistryEntry *entry, const char *key) {
    OSObject *value = entry->copyProperty(key);
    auto *number = OSDynamicCast(OSNumber, value);
    const unsigned result = number ? number->unsigned32BitValue() : 0;
    OSSafeReleaseNULL(value);
    return result;
}

unsigned touchUsage(IORegistryEntry *entry) {
    return entry ? (registryNumber(entry, "PrimaryUsagePage") << 16) |
                   (registryNumber(entry, "PrimaryUsage") & 0xffff) : 0;
}

bool registryFlag(IORegistryEntry *entry, const char *key) {
    OSObject *value = entry->copyProperty(key);
    const bool enabled = value == kOSBooleanTrue;
    OSSafeReleaseNULL(value);
    return enabled;
}

void sampleTouchService(IOService *driver) {
    IORegistryEntry *parent = driver->copyParentEntry(gIOServicePlane);
    auto *interface = OSDynamicCast(IOService, parent);
    touchServiceUsage.set(touchUsage(driver));
    touchInterfaceUsage.set(touchUsage(interface));
    touchServiceFlags.set((registryFlag(driver, "Built-In") ? 1 : 0) |
                          (registryFlag(driver, "DisplayIntegrated") ? 2 : 0));
    if (interface && interface->metaCast("IOHIDInterface"))
        touchInterfaceOpen.set(interface->isOpen(driver));
    OSSafeReleaseNULL(parent);

    OSObject *property = driver->copyProperty("Digitizer");
    const auto *digitizer = OSDynamicCast(OSDictionary, property);
    if (digitizer) {
        const auto *transducers = OSDynamicCast(OSArray, digitizer->getObject("Transducers"));
        touchTransducers.set(transducers ? transducers->getCount() : 0);
        touchCollection.set(digitizer->getObject("collectionDispatch") == kOSBooleanTrue);
    }
    OSSafeReleaseNULL(property);
}

const OSNumber *queueNumber(const OSDictionary *dict, const char *key) {
    return dict ? OSDynamicCast(OSNumber, dict->getObject(key)) : nullptr;
}

// Only inspect published diagnostics of open user clients of this touch service.
// Do not run serializers from the report callback or the display workloop.
void sampleTouchDelivery(IOService *driver) {
    const uint64_t started = muyu_touch27_latency_clock();
    int clients = 0, backboard = 0, queues = 0, head = -1, tail = -1;
    unsigned attempts = 0, drops = 0;
    OSIterator *iter = driver->getClientIterator();
    if (!iter) return;
    while (OSObject *object = iter->getNextObject()) {
        auto *client = OSDynamicCast(IOService, object);
        if (!client || client->isInactive() || !client->metaCast("IOHIDEventServiceUserClient") ||
            !driver->isOpen(client)) continue;
        ++clients;
        OSObject *creator = client->copyProperty("IOUserClientCreator");
        const auto *name = OSDynamicCast(OSString, creator);
        const char *process = name ? name->getCStringNoCopy() : nullptr;
        const char *separator = process ? strchr(process, ',') : nullptr;
        if (separator) {
            process = separator + 1;
            while (*process == ' ') ++process;
        }
        const bool isBackboard = process && !strcmp(process, "backboardd");
        OSSafeReleaseNULL(creator);
        if (!isBackboard) continue;
        ++backboard;

        OSObject *debug = client->copyProperty("DebugState");
        OSSerialize *xml = debug ? OSSerialize::withCapacity(1024) : nullptr;
        if (xml && debug->serialize(xml) && xml->getLength() <= 4096) {
            OSObject *decoded = OSUnserializeXML(xml->text(), xml->getLength());
            const auto *dict = OSDynamicCast(OSDictionary, decoded);
            const auto *queue = dict ? OSDynamicCast(OSDictionary, dict->getObject("EventQueue")) : nullptr;
            if (queue) {
                ++queues;
                // The stock serializer omits these keys when the values are zero.
                const auto *enqueued = queueNumber(dict, "EnqueueEventCount");
                const auto *dropped = queueNumber(dict, "DroppedEventCount");
                attempts += enqueued ? enqueued->unsigned32BitValue() : 0;
                drops += dropped ? dropped->unsigned32BitValue() : 0;
                const auto *read = queueNumber(queue, "head");
                const auto *write = queueNumber(queue, "tail");
                head = read ? static_cast<int>(read->unsigned32BitValue()) : -1;
                tail = write ? static_cast<int>(write->unsigned32BitValue()) : -1;
            }
            OSSafeReleaseNULL(decoded);
        }
        OSSafeReleaseNULL(xml);
        OSSafeReleaseNULL(debug);
    }
    iter->release();
    touchClients.set(clients);
    touchBackboardClients.set(backboard);
    touchBackboardEnqueue.set(attempts);
    touchBackboardDrop.set(drops);
    touchBackboardHead.set(queues == 1 ? head : -1);
    touchBackboardTail.set(queues == 1 ? tail : -1);
    touchBackboardQueues.set(queues);
    if (started && backboard == 1 && queues == 1) muyu_touch27_latency_queue(started, head, tail);
}
} // namespace

class MuyuButtonsHID : public IOHIDDevice {
    OSDeclareDefaultStructors(MuyuButtonsHID)
    IOWorkLoop *loop = nullptr;
    bool touch = false;
    MuyuTouchFinger active[kTouchFingers]{};
    unsigned activeCount = 0;
    uint64_t gesture = 0;
    static IOReturn send(OSObject *owner, void *bits, void *, void *, void *) {
        auto *self = static_cast<MuyuButtonsHID *>(owner);
        const uint8_t report[] = {2, static_cast<uint8_t>(reinterpret_cast<uintptr_t>(bits) & 0x0e)};
        auto *buffer = IOBufferMemoryDescriptor::withBytes(report, sizeof(report), kIODirectionNone);
        const IOReturn result = buffer ? self->handleReport(buffer, kIOHIDReportTypeInput, 0) : kIOReturnNoMemory;
        OSSafeReleaseNULL(buffer);
        return result;
    }
    struct TouchSample { const nvt_contact *points; unsigned count; uint64_t queued; };
    static IOReturn sendTouch(OSObject *owner, void *arg, void *, void *, void *) {
        auto *self = static_cast<MuyuButtonsHID *>(owner);
        const auto &sample = *static_cast<const TouchSample *>(arg);
        if (sample.queued) muyu_touch27_latency_sample(Touch27Gate, sample.queued, muyu_touch27_latency_now());
        MuyuTouchFinger fingers[NVT_SLOTS]{};
        for (unsigned i = 0; i < sample.count; ++i) {
            const auto &p = sample.points[i];
            fingers[i] = {uint8_t(p.tracking_id), muyuTouchAxis(p.x, NVT_LONG_AXIS_MAX),
                          muyuTouchAxis(p.y, NVT_SHORT_AXIS_MAX, true)};
        }
        MuyuTouchReport report;
        report.build(self->active, self->activeCount, fingers, sample.count);
        if (!report.downs && !report.moves && !report.ups) {
            if (!sample.count && self->gesture) {
                muyu_touch27_latency_hid_cancel(self->gesture);
                self->gesture = 0;
            }
            return kIOReturnSuccess;
        }
        const uint64_t reportStart = muyu_touch27_latency_clock();
        if (reportStart)
            self->gesture = muyu_touch27_latency_hid_submit(self->gesture, reportStart,
                report.startsContact(self->activeCount), report.moves != 0, report.endsContact());
        auto *buffer = IOBufferMemoryDescriptor::withBytes(report.bytes, sizeof(report.bytes), kIODirectionNone);
        const IOReturn rc = buffer ? self->handleReport(buffer, kIOHIDReportTypeInput, 0) : kIOReturnNoMemory;
        OSSafeReleaseNULL(buffer);
        if (reportStart) {
            const auto done = muyu_touch27_latency_now();
            muyu_touch27_latency_sample(Touch27Hid, reportStart, done);
            muyu_touch27_latency_hid_result(self->gesture, rc == kIOReturnSuccess, report.endsContact());
        }
        touchSent.add();
        touchResult.set(rc);
        if (rc == kIOReturnSuccess) {
            touchOk.add();
            self->activeCount = report.count;
            if (report.endsContact()) self->gesture = 0;
            for (unsigned i = 0; i < report.count; ++i) self->active[i] = report.next[i];
            for (unsigned i = 0; i < report.downs; ++i) downs.add();
            for (unsigned i = 0; i < report.moves; ++i) moves.add();
            for (unsigned i = 0; i < report.ups; ++i) ups.add();
        }
        return rc;
    }
public:
    void useTouch() { touch = true; }
    IOWorkLoop *getWorkLoop() const override { return loop; }
    OSString *newTransportString() const override { return OSString::withCString(touch ? "SPI" : "SPMI"); }
    OSString *newProductString() const override { return OSString::withCString(touch ? "Muyu Novatek touchscreen" : "Muyu physical buttons"); }
    IOReturn newReportDescriptor(IOMemoryDescriptor **out) const override {
        if (!out) return kIOReturnBadArgument;
        *out = IOBufferMemoryDescriptor::withBytes(touch ? kTouchDescriptor : descriptor,
                    touch ? sizeof(kTouchDescriptor) : sizeof(descriptor), kIODirectionNone);
        return *out ? kIOReturnSuccess : kIOReturnNoMemory;
    }
    bool start(IOService *provider) override {
        loop = IOWorkLoop::workLoop();
        if (touch && !(setProperty("Built-In", true) && setProperty("DisplayIntegrated", true) &&
                       setProperty("DigitizerCollectionDispatch", true))) return false;
        return loop && setProperty("HIDDefaultBehavior", true) && IOHIDDevice::start(provider);
    }
    void free() override { OSSafeReleaseNULL(loop); IOHIDDevice::free(); }
    IOReturn submit(uint8_t bits) {
        return loop->runAction(send, this, reinterpret_cast<void *>(uintptr_t(bits)));
    }
    void submitTouch(const nvt_contact *points, unsigned count) {
        // Only the Novatek pump submits touches. An empty sample still needs
        // the gate while a previously delivered contact is awaiting release.
        if (!count && !activeCount && !gesture) return;
        if (count) muyu_touch27_latency_arm();
        TouchSample sample{points, count > NVT_SLOTS ? NVT_SLOTS : count, muyu_touch27_latency_clock()};
        touchSubmitBegin.add();
        loop->runAction(sendTouch, this, &sample);
        touchSubmitDone.complete();
    }
};
OSDefineMetaClassAndStructors(MuyuButtonsHID, IOHIDDevice)

namespace {
MuyuButtonsHID *touchDevice;
unsigned hidMetadataInitialized;

MuyuButtonsHID *startHid(bool touch = false) {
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
    if (!hidMetadataInitialized) {
        void *handle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);
        if (!handle) { resource->release(); hid.set(-5); return nullptr; }
        // Both HID devices are instantiated from this kmod.  Initialize both
        // static constructors once; the first worker (buttons or touch) may
        // reach this block and must not skip the other class.
        muyu_buttons27_static_init();
        muyu_novatek27_static_init();
        metaCode.set(OSMetaClass::postModLoad(handle));
        hidMetadataInitialized = 1;
    }
    if (metaCode.get()) { resource->release(); hid.set(-5); return nullptr; }

    auto *device = new MuyuButtonsHID;
    if (device && touch) device->useTouch();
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

IOMemoryMap *findObserver(br_arbiter &arb, int &pon, int &gpio) {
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
            uint32_t gpioPpid = 0;
            PE_parse_boot_argn("muyu-volup-ppid", &gpioPpid, sizeof gpioPpid);
            if (!gpioPpid) gpioPpid = kGpioPpid;
            for (uint32_t i = 0; i < count; ++i) {
                const uint32_t map = coreReg[(BR_APID_MAP + i * 4) / 4];
                if (!map || !(map & (1u << 24)) || (cnfgReg[i] & 7u) != arb.ee) continue;
                const uint32_t ppid = (map >> 8) & 0xfff;
                if (ppid == kPonPpid && pon < 0) pon = static_cast<int>(i);
                if (ppid == gpioPpid && gpio < 0) gpio = static_cast<int>(i);
            }
            apid.set(pon);
            if (pon < 0) hardware.set(-3);
            else {
                observer = mapWindow(kObserver, ((uint64_t)BR_OBS_APID_STRIDE * count + 0xfff) & ~0xfffull);
                hardware.set(registers(observer) ? 2 : -4);
            }
            IOLog("MUYU BUTTONS PON apid=%d GPIO apid=%d ppid=0x%x\n", pon, gpio, unsigned(gpioPpid));
        }
    }
    OSSafeReleaseNULL(cnfg);
    OSSafeReleaseNULL(core);
    return observer;
}

void runButtons() {
    auto *device = startHid();
    br_arbiter arb{}; // APPS EE 0, read-only observer
    int pon = -1, gpio = -1;
    auto *map = findObserver(arb, pon, gpio);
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
        uint8_t gpioState = 0xff;
        uint8_t mask = rc == 0 ? muyuPonButtons(rt) : 0;
        if (gpio >= 0 && !br_read8(obs, &arb, gpio, kRtSts, &gpioState) && !(gpioState & 1))
            mask |= kReportVolumeUp;
        const uint8_t previous = debounce.stable;
        if (debounce.update(rc == 0, mask)) {
            stable.set(debounce.stable);
            if ((previous ^ debounce.stable) & 2) powerEdges.add();
            if ((previous ^ debounce.stable) & 8) downEdges.add();
            if (debounce.stable != previous)
                IOLog("MUYU BUTTONS event raw=%02x gpio=%02x stable=%02x power=%d vol-up=%d vol-down=%d\n",
                      unsigned(rt), unsigned(gpioState), unsigned(debounce.stable),
                      !!(debounce.stable & 2), !!(debounce.stable & 4), !!(debounce.stable & 8));
        }
        if (device) {
            if (!matched.get() && !matchDelay) {
                IORegistryEntry *driver = copyEventDriver(device, 4);
                matched.set(driver != nullptr);
                OSSafeReleaseNULL(driver);
                matchDelay = 17;
                if (matched.get()) IOLog("MUYU BUTTONS HID matched\n");
            }
            if (matchDelay) --matchDelay;
            if (submitDelay) --submitDelay;
            if (!rc && matched.get() && !submitDelay && delivered != debounce.stable) {
                const IOReturn result = device->submit(debounce.stable);
                submitCode.set(result);
                submits.add();
                IOLog("MUYU BUTTONS submit stable=%02x rc=%d\n", unsigned(debounce.stable), int(result));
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

void touchWorker(void *, wait_result_t) {
    // Start after the first real display frame; don't put SPI, firmware or HID
    // setup on the framebuffer's startup thread.
    for (unsigned i = 0; i < 180 && !muyu_touch27_display_frames(); ++i) IOSleep(1000);
    if (muyu_touch27_display_frames()) {
        touchDevice = startHid(true);
        touchHid.set(hid.get());
        if (!hidMetadataInitialized || metaCode.get()) touchStage.set(-12);
        else if (!native_novatek_touch_start() && touchStage.get() > 0) touchStage.set(-12);
        // The device can match even before a finger is detected. Checking here
        // also keeps registry traversal off the SPI thread's report path.
        for (unsigned i = 0; touchDevice && i < 120; ++i) {
            if (IOService *driver = copyEventDriver(touchDevice, 4, true)) {
                sampleTouchService(driver);
                // The device lives for the boot. Register once as a normal, non-seizing
                // client of this touchscreen's own event service; never touch its other clients.
                touchObserver.set(muyu_touch_event_open(driver, touchDevice, 0, driver, observeTouchEvent));
                __atomic_store_n(&touchMatch.value, 1, __ATOMIC_RELEASE);
                // First gather live HID evidence without inspecting any user client.
                while (!driver->isInactive() && touchObserver.get() == 1 && !touchDigitizerEvents.get())
                    IOSleep(2000);
                if (touchObserver.get() == 1 && touchDigitizerEvents.get()) {
                    for (unsigned sample = 0; sample < 60 && !driver->isInactive(); ++sample) {
                        sampleTouchDelivery(driver);
                        muyu_touch27_latency_publish();
                        IOSleep(2000);
                    }
                    touchDeliveryDone.set(1);
                }
                driver->release();
                break;
            }
            IOSleep(1000);
        }
    } else touchStage.set(-11);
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
    IOLog("MUYU BUTTONS start hw=%d\n", hardware.get());
}

extern "C" void muyu_touch27_start() {
    unsigned enabled = 0;
    if (!PE_parse_boot_argn("muyu-touch-drv", &enabled, sizeof(enabled)) || enabled != 1) return;
    if (touchStage.get()) return;
    touchStage.set(1);
    thread_t worker = nullptr;
    if (kernel_thread_start(touchWorker, nullptr, &worker) == KERN_SUCCESS) thread_deallocate(worker);
    else touchStage.set(-10);
}

extern "C" void muyu_touch27_bus_status(int step, const uint8_t *id) {
    if (id) {
        idHi.set((unsigned(id[0]) << 16) | (unsigned(id[1]) << 8) | id[2]);
        idLo.set((unsigned(id[3]) << 16) | (unsigned(id[4]) << 8) | id[5]);
    }
    touchStage.set(step);
}

extern "C" void muyu_touch27_raw_frame(int valid) {
    if (valid) frames.add();
    else spiErrors.add();
}

extern "C" void muyu_touch27_poll(nvt_poll_result kind, unsigned counter, unsigned type) {
    pollCount.add();
    if (kind == NVT_POLL_BAD_HEADER) badHeaders.add();
    if (kind == NVT_POLL_REPEAT) repeats.add();
    if (kind == NVT_POLL_OTHER_TYPE) otherTypes.add();
    if (kind == NVT_POLL_BAD_READ) badReads.add();
    if (kind != NVT_POLL_BUS && kind != NVT_POLL_BAD_HEADER) {
        peekCounter.set(counter);
        peekType.set(type);
    }
}

extern "C" void muyu_touch27_baseline(unsigned type, bool ready, unsigned samples) {
    baselineType.set(type);
    baselineReady.set(ready);
    baselineSamples.set(samples);
}

extern "C" void muyu_touch27_point_begin() { pointBegin.add(); }

extern "C" void muyu_touch27_point_sample(int count, unsigned invalid) {
    if (!count && !invalid) pointEmpty.add();
    if (invalid) __atomic_add_fetch(&pointInvalid.value, static_cast<int32_t>(invalid), __ATOMIC_RELAXED);
    if (count < 0) pointErrors.add();
    pointReads.complete();
}

extern "C" {
volatile uint32_t native_touch_hid_reports;
int native_touch_sink_ready() { return touchMatch.get(); }
void native_touch_publish(const nvt_contact *points, unsigned count) {
    contacts.set(count);
    if (count) { contactFrames.add(); rawX.set(points[0].x); rawY.set(points[0].y); }
    if (!__atomic_load_n(&touchMatch.value, __ATOMIC_ACQUIRE)) return;
    touchDevice->submitTouch(points, count);
    native_touch_hid_reports = touchOk.get();
}
bool muyu_touch27_status(char *row, size_t capacity, unsigned line) {
    if (!touchStage.get()) return false;
    switch (line) {
    case 0:
        snprintf(row, capacity, "TOUCH NVT st=%d id=%06x%06x frames=%d errors=%d", touchStage.get(),
                 unsigned(idHi.get()), unsigned(idLo.get()), frames.get(), spiErrors.get());
        break;
    case 1:
        snprintf(row, capacity, "TOUCH RAW contacts=%d last=%d,%d", contacts.get(), rawX.get(), rawY.get());
        break;
    case 2:
        snprintf(row, capacity, "TOUCH HID st=%d match=%d ok=%d/%d rc=%x down/move/up=%d/%d/%d",
                 touchHid.get(), touchMatch.get(), touchOk.get(), touchSent.get(), unsigned(touchResult.get()),
                 downs.get(), moves.get(), ups.get());
        break;
    case 3:
        if (touchStage.get() == 10) {
            snprintf(row, capacity, "TOUCH POINTS reads=%d empty=%d invalid=%d errors=%d",
                     pointReads.get(), pointEmpty.get(), pointInvalid.get(), pointErrors.get());
            break;
        }
        snprintf(row, capacity, "TOUCH POLL n=%d bad=%d repeat=%d other=%d rd=%d seq=%d type=%d",
                 pollCount.get(), badHeaders.get(), repeats.get(), otherTypes.get(), badReads.get(),
                 peekCounter.get(), peekType.get());
        break;
    case 4:
        if (touchStage.get() == 10) {
            snprintf(row, capacity, "TOUCH SOURCE=native contact-frames=%d", contactFrames.get());
            break;
        }
        snprintf(row, capacity, "TOUCH BASE ready=%d samples=%d type=%d contact-frames=%d",
                 baselineReady.get(), baselineSamples.get(), baselineType.get(), contactFrames.get());
        break;
    case 5:
        snprintf(row, capacity, "TOUCH SERVICE primary=%x:%x interface=%x:%x flags=%x",
                 unsigned(touchServiceUsage.get()) >> 16, unsigned(touchServiceUsage.get()) & 0xffff,
                 unsigned(touchInterfaceUsage.get()) >> 16, unsigned(touchInterfaceUsage.get()) & 0xffff,
                 unsigned(touchServiceFlags.get()));
        break;
    case 6:
        snprintf(row, capacity, "TOUCH PARSE if-open=%d transducers=%d collection=%d",
                 touchInterfaceOpen.get(), touchTransducers.get(), touchCollection.get());
        break;
    case 7:
        snprintf(row, capacity, "TOUCH EVENTS observer=%d digitizer=%d total=%d",
                 touchObserver.get(), touchDigitizerEvents.get(), touchEvents.get());
        break;
    case 8: {
        const char *done = touchDeliveryDone.get() ? " end" : "";
        if (touchClients.get() < 0) {
            snprintf(row, capacity, "TOUCH QUEUE waiting for sample%s", done);
        } else if (touchBackboardQueues.get() <= 0) {
            snprintf(row, capacity, "TOUCH QUEUE clients=%d bb=%d q=%d enq/drop=n/a%s",
                     touchClients.get(), touchBackboardClients.get(), touchBackboardQueues.get(), done);
        } else {
            snprintf(row, capacity, "TOUCH QUEUE clients=%d bb=%d q=%d enq/drop=%u/%u h/t=%d/%d%s",
                     touchClients.get(), touchBackboardClients.get(), touchBackboardQueues.get(),
                     unsigned(touchBackboardEnqueue.get()), unsigned(touchBackboardDrop.get()),
                     touchBackboardHead.get(), touchBackboardTail.get(), done);
        }
        break;
    }
    case 9: {
        // Acquire the completion before reading its associated start counter.
        const unsigned readDone = pointReads.completed();
        const unsigned readBegin = unsigned(pointBegin.get());
        const unsigned submitDone = touchSubmitDone.completed();
        const unsigned submitBegin = unsigned(touchSubmitBegin.get());
        snprintf(row, capacity, "TOUCH PIPE read=%u/%u hid=%u/%u empty=%u bad=%u err=%u st=%d",
                 readDone, readBegin, submitDone, submitBegin, unsigned(pointEmpty.get()),
                 unsigned(pointInvalid.get()), unsigned(pointErrors.get()), touchStage.get());
        break;
    }
    default: return false;
    }
    return true;
}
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
