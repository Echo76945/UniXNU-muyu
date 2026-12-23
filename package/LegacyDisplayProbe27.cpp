// SPDX-License-Identifier: BSD-2-Clause-Patent
// Adapted from UniXNU-sheng 1dea4c6533b7d178e31292dac2dd1970ceebf487.
// Muyu 24A446: firmware GOP only, using the original display family lifecycle.
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IODeviceTreeSupport.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOUserClient.h>
#include <IOKit/IOWorkLoop.h>
#include <libkern/c++/OSMetaClass.h>
#include <libkern/c++/OSSerialize.h>
#include <libkern/c++/OSData.h>
#include <kern/task.h>
#include "OriginalLegacyFramebufferABI.h"
#include "SmpS0Probe.h"
#include "Touch27Latency.h"
#include <sys/proc.h>
#include <pexpert/pexpert.h>
#include <mach/kmod.h>
#include <machine/machine_routines.h>
#include <stdarg.h>
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wunused-function"
#include "BootProgressCore.h"
#include "BootProgressDisplay.h"
#pragma clang diagnostic pop
extern "C" kmod_info_t g_kernel_kmod_info;
extern "C" void native_legacy_display_static_init(void) __asm__("__GLOBAL__sub_I_NativeLegacyDisplay.cpp");
extern "C" IOService *native_legacy_display_allocate(void);
extern "C" void native_gop_presenter_static_init(void) __asm__("__GLOBAL__sub_I_NativeGOPPresenter.cpp");
extern "C" IOService *native_gop_presenter_create(void);
extern "C" void native_gop_presenter_set_source(IOService *, IOService *);
extern "C" bool native_gop_gpu_offer(IOService *, void *, IOMemoryDescriptor *, uint64_t, uint32_t, uint32_t, uint32_t);
extern "C" void muyu_buttons27_start();
extern "C" bool muyu_buttons27_status(char *, size_t, unsigned);
extern "C" void muyu_buttons_probe(void);
extern "C" void muyu_touch27_start();
extern "C" void sheng_backlight_probe(void);
extern "C" void uke_sleep_probe(void) __attribute__((weak_import));
extern "C" bool muyu_touch27_status(char *, size_t, unsigned);
// The board archive uses IOKit flags, which hide this kernel-private declaration.
extern "C" void thread_terminate_self(void);
static IOService *pendingLegacyDisplay;
static IOService *activeGOPNub;
static IOService *gpuHandoffPresenter;
static IOService *activeLegacyDisplay;
static IORegistryEntry *unitScaleChosen;
static bool unitScaleAdded,unitRotationAdded;
static void finishUnitScalePolicy(bool keep) {
    if(unitScaleChosen && !keep) {
        if(unitScaleAdded)unitScaleChosen->removeProperty("display-scale");
        if(unitRotationAdded)unitScaleChosen->removeProperty("display-rotation");
    }
    OSSafeReleaseNULL(unitScaleChosen);unitScaleAdded=false;unitRotationAdded=false;
}
static bool publishOrMatchWord(IORegistryEntry *entry,const char *key,uint32_t value,bool &added) {
    OSObject *previous=entry->getProperty(key);
    if(previous) {
        OSData *data=OSDynamicCast(OSData,previous);uint32_t word=0;
        if(!data || data->getLength()!=sizeof(word))return false;
        memcpy(&word,data->getBytesNoCopy(),sizeof(word));return word==value;
    }
    OSData *data=OSData::withBytes(&value,sizeof(value));
    bool result=data && entry->setProperty(key,data);OSSafeReleaseNULL(data);added=result;return result;
}
extern "C" {
volatile uint32_t native_legacy_stage;
volatile int native_legacy_meta_status=-1;
volatile uint32_t native_legacy_init_result,native_legacy_start_result,native_legacy_probe_match;
volatile uint32_t native_legacy_parent_match,native_legacy_object_size,native_legacy_released;
volatile uint64_t native_legacy_object,native_legacy_nub,native_legacy_workloop;
volatile uint32_t native_legacy_guard_slot;
volatile uint64_t native_legacy_guard_object,native_legacy_guard_caller;
volatile int native_legacy_surface_status=-1;
volatile uint32_t native_legacy_surface_found;
volatile uint64_t native_legacy_video_base,native_legacy_video_bytes;
volatile uint64_t native_legacy_gop_map,native_legacy_gop_virtual,native_legacy_gop_physical,native_legacy_gop_bytes;
volatile uint32_t native_legacy_gop_width,native_legacy_gop_height;
volatile uint32_t native_legacy_registration_calls,native_legacy_properties_length;
volatile uint32_t native_legacy_dt_attached;
volatile int native_legacy_unit_scale_status=-1;
volatile uint32_t native_legacy_unit_scale_calls,native_legacy_chosen_scale,native_legacy_chosen_rotation;
volatile uint32_t native_legacy_pm_stage,native_legacy_pm_calls,native_legacy_pm_callbacks,native_legacy_pm_ordinal;
volatile int native_legacy_pm_status=-1;
volatile uint32_t native_legacy_swap_validation_calls,native_legacy_swap_validation_result,native_legacy_swap_validation_reason;
volatile uint32_t native_legacy_swap_accepted_count,native_legacy_swap_rejected_count,native_legacy_rej_reason;
volatile uint64_t native_legacy_swap_request,native_legacy_swap_surface;
volatile uint32_t native_legacy_transfer_calls;
volatile int native_legacy_transfer_status=-1;
volatile uint64_t native_legacy_transfer_bytes,native_legacy_transfer_request;
extern volatile uint64_t native_legacy_swap_timeouts;
volatile uint32_t native_legacy_retirement_calls;
volatile uint64_t native_legacy_retired_current,native_legacy_retired_pending;
char native_legacy_properties[4096];
volatile uint32_t native_legacy_client_calls,native_legacy_client_type;
volatile int native_legacy_client_pid,native_legacy_client_status=-1;
volatile uint64_t native_legacy_client_task,native_legacy_client_object;
char native_legacy_client_class[64];
extern kern_return_t OSKextLoadKextWithIdentifier(const char *);
volatile uint32_t native_legacy_prepare_calls;
static bool displayTrace;
static bool displayConsoleReleased;
static bool displayTransferSucceeded;
static unsigned logoStatusFrames;
void muyu_logo_process_snapshot(unsigned, int *, int *, unsigned *, unsigned *, uint64_t *);
void boot_process_capture(void);
void boot_process_snapshot(void);
void boot_ui_trace_main_snapshot(void);
void muyu_logo_prepare_ui_sample(unsigned, unsigned, unsigned, unsigned);
extern char boot_process_rows[10][120];
extern char boot_ui_trace_rows[14][120], boot_ui_trace_label[120];
extern char boot_ui_workloop_rows[15][120];
extern char muyu_logo_container_rows[2][120];
extern volatile unsigned boot_process_passes, boot_process_busy;

// Uke's 24A446 trace observes these selectors on either side of the client lock.
static constexpr unsigned displaySelectors[] = {3, 4, 5, 6, 72};
void muyu_set_display_method_trace(void (*)(IOUserClient *, uint32_t, uint32_t, bool));
static struct {
    unsigned entered, returned, failed, lastError;
} displayMethods[sizeof(displaySelectors) / sizeof(displaySelectors[0])];

__attribute__((noinline)) void muyu_display_method_trace(IOUserClient *client, uint32_t selector,
                                                        uint32_t result, bool returned) {
    if (!displayTrace || !client->metaCast("IOMobileFramebufferUserClient")) return;
    for (unsigned i = 0; i < sizeof(displaySelectors) / sizeof(displaySelectors[0]); ++i) {
        if (selector != displaySelectors[i]) continue;
        auto &method = displayMethods[i];
        if (!returned) {
            __atomic_add_fetch(&method.entered, 1, __ATOMIC_RELAXED);
        } else {
            if (result) {
                __atomic_store_n(&method.lastError, result, __ATOMIC_RELAXED);
                __atomic_add_fetch(&method.failed, 1, __ATOMIC_RELAXED);
            }
            __atomic_add_fetch(&method.returned, 1, __ATOMIC_RELEASE);
        }
        break;
    }
}

static bool logoUiHistoryEnabled() {
    unsigned enabled = 0;
    return PE_parse_boot_argn("muyu-logo-ui-history", &enabled, sizeof(enabled)) && enabled == 1;
}

static void logoProcessWorker(void *, wait_result_t) {
    // User stack reads may fault. Keep them off the worker that publishes the panel.
    if (logoUiHistoryEnabled()) {
        const uint64_t started = mach_absolute_time();
        constexpr unsigned samples[] = {180, 270, 360, 450};
        unsigned elapsed = 0;
        for (unsigned seconds : samples) {
            if (seconds > elapsed) IOSleep((seconds - elapsed) * 1000);
            uint64_t ns;
            absolutetime_to_nanoseconds(mach_absolute_time() - started, &ns);
            elapsed = static_cast<unsigned>(ns / 1000000000);
            if (elapsed > 480) break;
            if (elapsed > seconds + 15) continue; // Do not cluster overdue samples after a slow walk.
            muyu_logo_prepare_ui_sample(elapsed,
                __atomic_load_n(&logoStatusFrames, __ATOMIC_ACQUIRE),
                unsigned(native_legacy_swap_accepted_count), unsigned(native_legacy_retirement_calls));
            boot_process_capture();
            absolutetime_to_nanoseconds(mach_absolute_time() - started, &ns);
            elapsed = static_cast<unsigned>(ns / 1000000000);
        }
        thread_terminate_self();
        return;
    }
    char focus[32] = {};
    PE_parse_boot_argn("boot-ui-focus", focus, sizeof(focus));
    focus[sizeof(focus) - 1] = 0;
    const bool launchServices = !strcmp(focus, "lsd");
    IOSleep(90000);
    for (unsigned pass = 0; pass < 3; ++pass) {
        if (pass) IOSleep(launchServices && pass == 2 ? 150000 : 30000);
        boot_process_capture();
    }
    thread_terminate_self();
}

static void drawLogoDetails(bp_display &panel) {
    const auto display = reinterpret_cast<const unsigned char *>(activeLegacyDisplay);
    uint32_t requested = 0, powered = 0;
    uintptr_t current = 0, pending = 0, vsync = 0;
    memcpy(&requested, display + kLegacyRequested, sizeof(requested));
    memcpy(&powered, display + kLegacyPowered, sizeof(powered));
    memcpy(&current, display + kLegacyCurrentSwap, sizeof(current));
    memcpy(&pending, display + kLegacyPendingHead, sizeof(pending));
    memcpy(&vsync, display + kLegacyVsyncClients, sizeof(vsync));
    char row[BP_COLS];
    snprintf(row, sizeof(row), "24A446 UI trace: requested=%u powered=%u current=%u pending=%u vsync-client=%u",
             requested, powered, unsigned(current != 0), unsigned(pending != 0), unsigned(vsync != 0));
    bp_line_bg(&panel, 6, row, 0x00ffffff, 0x00202020);
    snprintf(row, sizeof(row), "IOMFB calls: enter/return/fail/last error");
    bp_line_bg(&panel, 7, row, 0x00ffffff, 0x00202020);
    for (unsigned i = 0; i < sizeof(displaySelectors) / sizeof(displaySelectors[0]); ++i) {
        const auto &method = displayMethods[i];
        const unsigned returned = __atomic_load_n(&method.returned, __ATOMIC_ACQUIRE);
        snprintf(row, sizeof(row), "selector %u: %u/%u/%u/0x%x", displaySelectors[i],
                 __atomic_load_n(&method.entered, __ATOMIC_RELAXED), returned,
                 __atomic_load_n(&method.failed, __ATOMIC_RELAXED),
                 __atomic_load_n(&method.lastError, __ATOMIC_RELAXED));
        bp_line_bg(&panel, 8 + i, row, 0x00ffffff, 0x00202020);
    }
    boot_process_snapshot();
    boot_ui_trace_main_snapshot();
    snprintf(row, sizeof(row), "Process snapshots=%u capture-busy=%u", unsigned(boot_process_passes),
             __atomic_load_n(&boot_process_busy, __ATOMIC_ACQUIRE));
    bp_line_bg(&panel, 13, row, 0x00ffffff, 0x00202020);
    for (unsigned i = 0; i < 3; ++i) {
        const char *text = i < 2 && muyu_logo_container_rows[i][0] ? muyu_logo_container_rows[i] : boot_process_rows[i];
        bp_line_bg(&panel, 14 + i, text, 0x00ffffff, 0x00202020);
    }
    bp_line_bg(&panel, 17, boot_ui_trace_label, 0x00ffffff, 0x00202020);
    for (unsigned i = 0; i < 14; ++i) bp_line_bg(&panel, 18 + i, boot_ui_trace_rows[i], 0x00ffffff, 0x00202020);
    for (unsigned i = 0; i < sizeof(boot_ui_workloop_rows) / sizeof(boot_ui_workloop_rows[0]); ++i) {
        bp_line_bg(&panel, 32 + i, boot_ui_workloop_rows[i], 0x00ffffff, 0x00202020);
    }
}

static int liveLogoProcess(int pid) {
    if (pid <= 0) return 0;
    proc_t p = proc_find(pid);
    if (!p) return 0;
    const bool live = !proc_exiting(p);
    proc_rele(p);
    return live ? pid : 0;
}

static bool bindLogoStatusPanel(bp_display &panel) {
    PE_Video video = {};
    if (PE_current_console(&video) || !video.v_width || !video.v_height || video.v_depth != 32 || video.v_rotate ||
        video.v_width != native_legacy_gop_width || video.v_height != native_legacy_gop_height ||
        video.v_baseAddr != native_legacy_gop_physical || video.v_rowBytes < video.v_width * 4 ||
        !native_legacy_gop_virtual || (native_legacy_gop_virtual & 3) || (video.v_rowBytes & 3) ||
        video.v_rowBytes > UINT32_MAX || native_legacy_gop_bytes / video.v_height != video.v_rowBytes) {
        return false;
    }
    panel.frame = native_legacy_gop_virtual;
    panel.width = (unsigned)video.v_width;
    panel.height = (unsigned)video.v_height;
    panel.stride = (unsigned)video.v_rowBytes;
    panel.scale = panel.width >= 2160 && panel.height >= 1400 ? 3 : 1;
    panel.bound = 1;
    return true;
}

static bp_display s0Panel;
static IOWorkLoop *s0Loop;
static unsigned s0Enabled;
static bool s0CopyObserved;
static uint64_t s0FirstAt, s0TouchAt;
static MuyuS0Window s0Window;
static muyu_s0_cpu_snapshot s0Samples[2];
static constexpr unsigned s0HeaderRow = 23; // Below the touch latency panel.

static void startS0Observation() {
    unsigned enabled = 0;
    if (!PE_parse_boot_argn("muyu-s0-diag", &enabled, sizeof(enabled)) || enabled != 1 ||
        !bindLogoStatusPanel(s0Panel)) return;
    unsigned logoStatus = 0;
    if (PE_parse_boot_argn("muyu-logo-status", &logoStatus, sizeof(logoStatus)) && logoStatus == 1) return;
    auto *loop = activeLegacyDisplay->getWorkLoop();
    if (!loop) return;
    s0Panel.width = s0Panel.width > 594 ? 594 : s0Panel.width;
    s0Panel.scale = 1;
    if (s0Panel.width < 570 || s0Panel.height <= 36 * 14) return;
    s0Loop = loop;
    __atomic_store_n(&s0Enabled, 1u, __ATOMIC_RELEASE);
}

static void drawS0Sample(const muyu_s0_cpu_snapshot &s, unsigned row, char label, uint64_t elapsedMs) {
    char text[BP_COLS];
    snprintf(text, sizeof(text), "%c +%llu ms online=%u boot/cpu=%d/%d ArmCpu/GIC=%u/%u SMP/secondary=%u/%u",
             label, (unsigned long long)elapsedMs, s.online, s.boot_cpu, s.current_cpu,
             s.armcpu_registered, s.gic_ready, s.smp_requested, s.secondary_started);
    bp_line_bg(&s0Panel, row++, text, 0xffffff, 0x202020);
    snprintf(text, sizeof(text), "IRQ phase=%u max-drain=%u long=%llu unhandled=%llu IPI tx/rx=%llu/%llu",
             s.irq_phase, s.longest_drain, (unsigned long long)s.long_drains, (unsigned long long)s.unhandled_spi,
             (unsigned long long)s.ipi_sent, (unsigned long long)s.ipi_received);
    bp_line_bg(&s0Panel, row++, text, 0xffffff, 0x202020);
    if (!s.cpu_context_valid) {
        bp_line_bg(&s0Panel, row, "Boot CPU register and stack snapshot unavailable", 0xffffff, 0x202020);
        return;
    }
    snprintf(text, sizeof(text), "MPIDR=%016llx VBAR=%016llx TTBR1=%016llx DAIF=%llx",
             (unsigned long long)s.mpidr, (unsigned long long)s.vbar, (unsigned long long)s.ttbr1,
             (unsigned long long)s.daif);
    bp_line_bg(&s0Panel, row++, text, 0xffffff, 0x202020);
    snprintf(text, sizeof(text), "CPU data=%016llx IRQ stack=%016llx EXC stack=%016llx",
             (unsigned long long)s.cpu_data, (unsigned long long)s.irq_stack_top,
             (unsigned long long)s.exception_stack_top);
    bp_line_bg(&s0Panel, row++, text, 0xffffff, 0x202020);
    snprintf(text, sizeof(text), "CNTVCT=%llu CNTFRQ=%llu boot Timer IRQ=%u",
             (unsigned long long)s.cntvct, (unsigned long long)s.cntfrq, s.timer_on_boot_cpu);
    bp_line_bg(&s0Panel, row++, text, 0xffffff, 0x202020);
    snprintf(text, sizeof(text), "CNTV_CTL=%llx CNTV_CVAL=%llu", (unsigned long long)s.cntv_ctl,
             (unsigned long long)s.cntv_cval);
    bp_line_bg(&s0Panel, row, text, 0xffffff, 0x202020);
}

// A successful swap replaces the pixels. Sample twice on the existing
// display gate and repaint only during the bounded notice and result windows.
extern "C" __attribute__((noinline)) void muyu_s0_cpu_present(void) {
    if (!__atomic_load_n(&s0Enabled, __ATOMIC_ACQUIRE) || !s0Loop->inGate() || !s0CopyObserved) return;
    s0CopyObserved = false;
    const uint64_t touch = __atomic_load_n(&s0TouchAt, __ATOMIC_ACQUIRE);
    if (s0Window.first && !s0Window.firstPaintsLeft && !touch) return;
    const uint64_t now = muyu_touch27_latency_now();
    const auto action = s0Window.frame(now, touch);
    switch (action) {
        case MuyuS0Window::Wait: return;
        case MuyuS0Window::FirstAndPaint:
        case MuyuS0Window::PaintFirst:
            if (action == MuyuS0Window::FirstAndPaint) {
                muyu_s0_cpu_sample(&s0Samples[0]);
                __atomic_store_n(&s0FirstAt, now, __ATOMIC_RELEASE);
            }
            s0Panel.colors[s0HeaderRow][0] = 0;
            bp_line_bg(&s0Panel, s0HeaderRow, "MUYU S0 A: first observed GOP copy, waiting for B", 0xffffff, 0x202020);
            __asm__ volatile("dsb sy" ::: "memory");
            return;
        case MuyuS0Window::Done: __atomic_store_n(&s0Enabled, 0u, __ATOMIC_RELEASE); return;
        case MuyuS0Window::LastAndPaint: muyu_s0_cpu_sample(&s0Samples[1]); break;
        case MuyuS0Window::Paint: break;
    }
    memset(s0Panel.colors, 0, sizeof(s0Panel.colors));
    bp_line_bg(&s0Panel, s0HeaderRow, "MUYU S0 CPU - two post-copy samples", 0xffffff, 0x202020);
    drawS0Sample(s0Samples[0], 24, 'A', 0);
    drawS0Sample(s0Samples[1], 30, 'B', (s0Window.last - s0Window.first) / 1000000);
    __asm__ volatile("dsb sy" ::: "memory");
}

static unsigned touchLatencyEnabled;
static uint64_t touchLatencyStart;
static uint64_t touchLatencyTimeoutBase;
static uint64_t touchLatencyFirstCopy;
static touch27_latency::Trace touchLatencyTrace;
static touch27_latency::SwapTiming touchLatencySwaps;
static unsigned touchLatencyUntracked, touchLatencyUnmatched, touchLatencyFailed, touchLatencyRetireMiss;
static Touch27Latency touchLatency[Touch27StageCount];
static bp_display touchLatencyPanel;

extern "C" uint64_t muyu_touch27_latency_now() {
    uint64_t ns;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns;
}

extern "C" void muyu_touch27_latency_arm() {
    if (__atomic_load_n(&s0Enabled, __ATOMIC_ACQUIRE) && !__atomic_load_n(&s0TouchAt, __ATOMIC_RELAXED)) {
        const uint64_t first = __atomic_load_n(&s0FirstAt, __ATOMIC_ACQUIRE);
        if (first) {
            const uint64_t at = muyu_touch27_latency_now();
            if (MuyuS0Window::afterIdle(first, at))
                __atomic_store_n(&s0TouchAt, at, __ATOMIC_RELEASE);
        }
    }
    if (!__atomic_load_n(&touchLatencyEnabled, __ATOMIC_ACQUIRE) ||
        __atomic_load_n(&touchLatencyStart, __ATOMIC_RELAXED)) return;
    // Only the Novatek pump publishes touch samples.
    touchLatencyTimeoutBase = native_legacy_swap_timeouts;
    __atomic_store_n(&touchLatencyStart, muyu_touch27_latency_now(), __ATOMIC_RELEASE);
}

extern "C" uint64_t muyu_touch27_latency_clock() {
    const uint64_t start = __atomic_load_n(&touchLatencyStart, __ATOMIC_ACQUIRE);
    if (!start) return 0;
    const uint64_t now = muyu_touch27_latency_now();
    return touch27_latency::inWindow(start, now) ? now : 0;
}

extern "C" void muyu_touch27_latency_sample(Touch27Stage stage, uint64_t start, uint64_t end) {
    const uint64_t window = __atomic_load_n(&touchLatencyStart, __ATOMIC_ACQUIRE);
    if (stage < Touch27StageCount && touch27_latency::spanInWindow(window, start, end))
        touchLatency[stage].record(end - start);
}

extern "C" uint64_t muyu_touch27_latency_hid_submit(uint64_t id, uint64_t at, bool down, bool move, bool up) {
    if (!touch27_latency::inWindow(__atomic_load_n(&touchLatencyStart, __ATOMIC_ACQUIRE), at)) return id;
    return touchLatencyTrace.submitGesture(id, down, move, up, at);
}

extern "C" void muyu_touch27_latency_hid_result(uint64_t id, int success, int lift) {
    const auto at = muyu_touch27_latency_clock();
    if (!at) return;
    touchLatencyTrace.finishGesture(id, success != 0, lift != 0, at);
}

extern "C" void muyu_touch27_latency_hid_cancel(uint64_t id) {
    const auto at = muyu_touch27_latency_clock();
    if (at) touchLatencyTrace.cancelGesture(id, at);
}

extern "C" void muyu_touch27_latency_queue(uint64_t started, int head, int tail) {
    if (head < 0 || tail < 0) return;
    const auto now = muyu_touch27_latency_clock();
    if (touch27_latency::spanInWindow(__atomic_load_n(&touchLatencyStart, __ATOMIC_ACQUIRE), started, now))
        touchLatencyTrace.accountQueue(started, now, head, tail);
}

static void touchLatencySync(uint64_t at) {
    const auto count = native_legacy_swap_timeouts;
    touchLatencyTrace.syncTimeouts(count, at);
    touchLatencySwaps.sync(count);
}

extern "C" void muyu_touch27_latency_validate_begin(const void *request) {
    const auto at = muyu_touch27_latency_clock();
    touchLatencySync(at);
    if (at) touchLatencyTrace.observe(request, touch27_latency::Trace::ValidateBegin, at);
}

extern "C" void muyu_touch27_latency_selected(const void *request) {
    const auto at = muyu_touch27_latency_clock();
    touchLatencySync(at);
    if (at) touchLatencyTrace.observe(request, touch27_latency::Trace::Selected, at);
}

extern "C" void muyu_touch27_latency_copy_stage(const void *request, bool completed) {
    const auto at = muyu_touch27_latency_clock();
    touchLatencySync(at);
    if (!at) return;
    using Trace = touch27_latency::Trace;
    const auto id = touchLatencyTrace.requestId(request);
    if (!touchLatencyTrace.observeId(id, completed ? Trace::CopyEnd : Trace::CopyBegin, at)) return;
    if (completed) {
        const auto row = touchLatencyTrace.readRequestId(id);
        muyu_touch27_latency_sample(Touch27Copy, row.time[Trace::CopyBegin], at);
        if (!touchLatencyFirstCopy) __atomic_store_n(&touchLatencyFirstCopy, at, __ATOMIC_RELAXED);
        const auto validated = touchLatencySwaps.markCopied(request, at);
        if (validated) muyu_touch27_latency_sample(Touch27ValidateToCopy, validated, at);
        else __atomic_add_fetch(&touchLatencyUnmatched, 1u, __ATOMIC_RELAXED);
    }
}

static void touchLatencyValidate(bool accepted, const void *request) {
    const auto now = muyu_touch27_latency_clock();
    touchLatencySync(now);
    if (!now) return;
    if (!accepted) {
        touchLatencyTrace.observe(request, touch27_latency::Trace::Rejected, now);
        return;
    }
    touchLatencyTrace.observe(request, touch27_latency::Trace::ValidateEnd, now);
    if (!touchLatencySwaps.remember(request, now)) __atomic_add_fetch(&touchLatencyUntracked, 1u, __ATOMIC_RELAXED);
}

static void touchLatencyTransfer(IOReturn status, const void *request) {
    const auto now = muyu_touch27_latency_clock();
    touchLatencySync(now);
    if (!now) return;
    if (status != kIOReturnSuccess) {
        __atomic_add_fetch(&touchLatencyFailed, 1u, __ATOMIC_RELAXED);
        touchLatencyTrace.observe(request, touch27_latency::Trace::TransferFail, now);
        return;
    }
    touchLatencyTrace.observe(request, touch27_latency::Trace::TransferDone, now);
}

extern "C" uint64_t muyu_touch27_latency_retiring(const void *request) {
    const auto now = muyu_touch27_latency_clock();
    touchLatencySync(now);
    const auto timing = touchLatencySwaps.beginRetire(request);
    if (!now) return 0;
    if (!timing.copied) __atomic_add_fetch(&touchLatencyRetireMiss, 1u, __ATOMIC_RELAXED);
    return touchLatencyTrace.beginRetire(request, now);
}

static void touchLatencyDrawResult();

extern "C" void muyu_touch27_latency_retire_end(uint64_t id) {
    const auto now = muyu_touch27_latency_clock();
    touchLatencySync(now);
    if (now) {
        using Trace = touch27_latency::Trace;
        const auto row = touchLatencyTrace.readRequestId(id);
        if (touchLatencyTrace.observeId(id, Trace::RetireEnd, now))
            muyu_touch27_latency_sample(Touch27CopyToRetire, row.time[Trace::CopyEnd], now);
    }
    // Draw after the original completion has returned and its end is recorded.
    touchLatencyDrawResult();
}

static void startTouchLatency() {
    unsigned enabled = 0;
    if (!PE_parse_boot_argn("muyu-touch-latency", &enabled, sizeof(enabled)) || enabled != 1 ||
        !bindLogoStatusPanel(touchLatencyPanel)) return;
    unsigned status = 0;
    if (PE_parse_boot_argn("muyu-logo-status", &status, sizeof(status)) && status == 1) return;
    // Limit stores to a small part of the mapped framebuffer. Keep the real stride.
    if (touchLatencyPanel.width > 600) touchLatencyPanel.width = 600;
    touchLatencyPanel.scale = 1;
    if (touchLatencyPanel.width < 600 || touchLatencyPanel.height <= 23 * 14) return;
    __atomic_store_n(&touchLatencyEnabled, 1u, __ATOMIC_RELEASE);
}

static void touchLatencyTime(char *out, size_t cap, uint64_t at, uint64_t start) {
    if (!touch27_latency::inWindow(start, at)) strlcpy(out, "not_observed", cap);
    else snprintf(out, cap, "+%llums", (unsigned long long)((at - start) / 1000000));
}

struct TouchLatencyText {
    char *out;
    unsigned capacity, used = 0;
    void append(const char *format, ...) {
        if (used >= capacity - 1) return;
        va_list args;
        va_start(args, format);
        const int written = vsnprintf(out + used, capacity - used, format, args);
        va_end(args);
        if (written < 0) return;
        const unsigned remaining = capacity - used - 1;
        used += unsigned(written) > remaining ? remaining : unsigned(written);
    }
    void event(const char *name, uint64_t at, uint64_t start) {
        char time[24];
        touchLatencyTime(time, sizeof(time), at, start);
        append("  %s %s\n", name, time);
    }
};

extern "C" __attribute__((used, noinline)) unsigned muyu_touch27_latency_report(char *out, unsigned capacity) {
    if (!out || !capacity) return 0;
    out[0] = 0;
    TouchLatencyText text{out, capacity};
    const auto start = __atomic_load_n(&touchLatencyStart, __ATOMIC_ACQUIRE);
    text.append("M6-F clock=mach_absolute_time_ns arm=%llu window_ms=45000\n", (unsigned long long)start);
    text.append("Queue snapshots=%u pending=%u event_consumed=not_observed\n",
                __atomic_load_n(&touchLatencyTrace.queueSnapshots, __ATOMIC_RELAXED),
                __atomic_load_n(&touchLatencyTrace.queuePending, __ATOMIC_RELAXED));
    const auto queue = touchLatencyTrace.readQueue();
    text.event("queue_snapshot_begin", queue.begin, start);
    text.event("queue_snapshot_end", queue.end, start);
    if (queue.begin)
        text.append("  queue_snapshot_head=%d tail=%d\n", queue.head, queue.tail);
    else
        text.append("  queue_snapshot_head=not_observed tail=not_observed\n");
    using Trace = touch27_latency::Trace;
    const char *const gestureNames[] = {"report_down", "hid_submit", "hid_first_success", "report_move",
                                       "report_up", "hid_up_success", "abandoned_before_success"};
    for (unsigned i = 0; i < Trace::gestures; ++i) {
        const auto row = touchLatencyTrace.readGesture(i);
        if (!row.id) continue;
        text.append("GESTURE id=%llu\n", (unsigned long long)row.id);
        for (unsigned stage = 0; stage < Trace::GestureStageCount; ++stage)
            text.event(gestureNames[stage], row.time[stage], start);
        text.append("  event_consumed=not_observed gesture_complete=not_observed ui_transition=not_observed\n");
    }
    const char *const requestNames[] = {"validate_begin", "validate_end", "pending_head_selected", "copy_begin", "copy_end",
                                       "transfer_done", "retire_begin", "retire_end", "rejected", "transfer_failed", "timed_out"};
    for (unsigned i = 0; i < Trace::requests; ++i) {
        const auto row = touchLatencyTrace.readRequest(i);
        if (!row.id) continue;
        text.append("DISPLAY request=%llu relation=unconfirmed copy_attempts=%u retry_pending=%u closed=%u\n",
                    (unsigned long long)row.id, row.copyAttempts, row.retryPending, row.closed);
        for (unsigned stage = 0; stage < Trace::RequestStageCount; ++stage)
            text.event(requestNames[stage], row.time[stage], start);
    }
    text.append("request_enqueue=not_observed request_dequeue=not_observed next_frame_notify=not_observed\n");
    text.append("worker_wait_begin=not_observed worker_wake=not_observed run_begin=not_observed run_end=not_observed\n");
    text.append("lock_wait=not_observed lock_owner=not_observed condition_wait=not_observed timer_wake=not_observed\n");
    text.append("uncorrelated=%u gesture_capacity=%u request_capacity=%u total_gestures=%llu total_requests=%llu\n",
                __atomic_load_n(&touchLatencyTrace.uncorrelated, __ATOMIC_RELAXED), Trace::gestures, Trace::requests,
                (unsigned long long)touchLatencyTrace.gestureTotal(), (unsigned long long)touchLatencyTrace.requestTotal());
    text.append("overflow_gesture=%u overflow_request=%u duplicate_request=%u invalid_events=%u\n",
                __atomic_load_n(&touchLatencyTrace.gestureOverflow, __ATOMIC_RELAXED),
                __atomic_load_n(&touchLatencyTrace.requestOverflow, __ATOMIC_RELAXED),
                __atomic_load_n(&touchLatencyTrace.duplicateRequests, __ATOMIC_RELAXED),
                __atomic_load_n(&touchLatencyTrace.invalidEvents, __ATOMIC_RELAXED));
    text.append("END M6-F\n");
    return text.used;
}

extern "C" void boot_log_extra_text(const char *, unsigned) __attribute__((weak_import));

extern "C" void muyu_touch27_latency_publish() {
    // Only the existing delivery sampler publishes, after the measured window.
    static bool published;
    static char report[16384];
    const auto start = __atomic_load_n(&touchLatencyStart, __ATOMIC_ACQUIRE);
    if (published || !start) return;
    const auto now = muyu_touch27_latency_now();
    if (now < start || now - start < touch27_latency::windowNs) return;
    const auto length = muyu_touch27_latency_report(report, sizeof(report));
    if (!length || length == sizeof(report) - 1) return;
    if (&boot_log_extra_text) boot_log_extra_text(report, length);
    published = activeLegacyDisplay->setProperty("MuyuTouch27Latency", report);
}

static void drawTouchLatencyTimeline(uint64_t start, unsigned page) {
    using Trace = touch27_latency::Trace;
    touch27_latency::Trace::GestureRow gesture{};
    touch27_latency::Trace::RequestRow request{};
    for (unsigned i = 0; i < Trace::gestures; ++i) {
        const auto row = touchLatencyTrace.readGesture((page + i) % Trace::gestures);
        if (row.id) { gesture = row; break; }
    }
    for (unsigned i = 0; i < Trace::requests; ++i) {
        const auto row = touchLatencyTrace.readRequest((page + i) % Trace::requests);
        if (row.id) { request = row; break; }
    }
    char text[BP_COLS], a[24], b[24], c[24];
    if (gesture.id)
        snprintf(text, sizeof(text), "GESTURE id=%llu  all times from arm", (unsigned long long)gesture.id);
    else
        strlcpy(text, "GESTURE not_observed", sizeof(text));
    bp_line_bg(&touchLatencyPanel, 14, text, 0xffffff, 0x202020);
    touchLatencyTime(a, sizeof(a), gesture.time[Trace::HidSubmit], start);
    touchLatencyTime(b, sizeof(b), gesture.time[Trace::HidSuccess], start);
    touchLatencyTime(c, sizeof(c), gesture.time[Trace::HidUp], start);
    snprintf(text, sizeof(text), "HID submit=%s first_ok=%s up_ok=%s", a, b, c);
    bp_line_bg(&touchLatencyPanel, 15, text, 0xffffff, 0x202020);
    touchLatencyTime(a, sizeof(a), gesture.time[Trace::ReportDown], start);
    touchLatencyTime(b, sizeof(b), gesture.time[Trace::ReportMove], start);
    touchLatencyTime(c, sizeof(c), gesture.time[Trace::ReportUp], start);
    snprintf(text, sizeof(text), "Report down=%s move=%s up=%s", a, b, c);
    bp_line_bg(&touchLatencyPanel, 16, text, 0xffffff, 0x202020);
    if (request.id)
        snprintf(text, sizeof(text), "DISPLAY request=%llu relation=unconfirmed copy_attempts=%u",
                 (unsigned long long)request.id, request.copyAttempts);
    else
        strlcpy(text, "DISPLAY not_observed relation=unconfirmed", sizeof(text));
    bp_line_bg(&touchLatencyPanel, 17, text, 0xffffff, 0x202020);
    touchLatencyTime(a, sizeof(a), request.time[Trace::ValidateBegin], start);
    touchLatencyTime(b, sizeof(b), request.time[Trace::ValidateEnd], start);
    touchLatencyTime(c, sizeof(c), request.time[Trace::Selected], start);
    snprintf(text, sizeof(text), "Validate begin=%s end=%s selected=%s", a, b, c);
    bp_line_bg(&touchLatencyPanel, 18, text, 0xffffff, 0x202020);
    touchLatencyTime(a, sizeof(a), request.time[Trace::CopyBegin], start);
    touchLatencyTime(b, sizeof(b), request.time[Trace::CopyEnd], start);
    touchLatencyTime(c, sizeof(c), request.time[Trace::TransferDone], start);
    snprintf(text, sizeof(text), "Copy begin=%s end=%s transfer=%s", a, b, c);
    bp_line_bg(&touchLatencyPanel, 19, text, 0xffffff, 0x202020);
    touchLatencyTime(a, sizeof(a), request.time[Trace::RetireBegin], start);
    touchLatencyTime(b, sizeof(b), request.time[Trace::RetireEnd], start);
    snprintf(text, sizeof(text), "Retire begin=%s end=%s", a, b);
    bp_line_bg(&touchLatencyPanel, 20, text, 0xffffff, 0x202020);
    bp_line_bg(&touchLatencyPanel, 21,
        "event_consumed=not_observed gesture_complete=not_observed ui_transition=not_observed", 0xffffff, 0x202020);
    const char *const missing[] = {
        "request_enqueue=not_observed request_dequeue=not_observed next_frame_notify=not_observed",
        "worker_wait_begin=not_observed worker_wake=not_observed run_begin/end=not_observed",
        "lock_wait=not_observed condition_wait=not_observed timer_wake=not_observed",
        "lock_owner=not_observed full_report=MuyuTouch27Latency (IORegistry)"
    };
    bp_line_bg(&touchLatencyPanel, 22, missing[page % 4], 0xffffff, 0x202020);
}

static void touchLatencyPresent() {
    if (!__atomic_load_n(&touchLatencyStart, __ATOMIC_ACQUIRE)) return;
    const uint64_t now = muyu_touch27_latency_now();
    static uint64_t previous;
    muyu_touch27_latency_sample(Touch27FrameGap, previous, now);
    previous = now;
}

static void touchLatencyDrawResult() {
    const uint64_t start = __atomic_load_n(&touchLatencyStart, __ATOMIC_ACQUIRE);
    if (!start) return;
    const uint64_t now = muyu_touch27_latency_now();
    if (now < start || now - start < touch27_latency::windowNs ||
        now - start >= touch27_latency::windowNs + touch27_latency::resultNs) return;
    const unsigned page = unsigned((now - start - touch27_latency::windowNs) / 1000000000ull);
    const char *const names[] = {"SPI read", "Decode", "Matrix gap", "HID gate", "HID report", "GOP copy", "Frame gap",
                                 "Validate to copy", "Copy to retire"};
    static_assert(sizeof(names) / sizeof(names[0]) == Touch27StageCount, "one label per latency stage");
    memset(touchLatencyPanel.colors, 0, sizeof(touchLatencyPanel.colors));
    char heading[BP_COLS];
    snprintf(heading, sizeof(heading), "MUYU LATENCY (ms): samples / avg / P95 upper / max  page=%u", page);
    bp_line_bg(&touchLatencyPanel, 0, heading, 0xffffff, 0x202020);
    for (unsigned i = 0; i < Touch27StageCount; ++i) {
        const auto s = touchLatency[i].summary();
        char row[BP_COLS];
        if (s.count) snprintf(row, sizeof(row), "%s: %u / %u / %u / %u", names[i],
                              s.count, s.meanMs, s.p95LimitMs, s.maxMs);
        else snprintf(row, sizeof(row), "%s: no samples", names[i]);
        bp_line_bg(&touchLatencyPanel, i + 1, row, 0xffffff, 0x202020);
    }
    char swaps[BP_COLS];
    snprintf(swaps, sizeof(swaps), "SWAP timeouts=%llu fail/full=%u/%u miss copy/retire=%u/%u",
             static_cast<unsigned long long>(native_legacy_swap_timeouts - touchLatencyTimeoutBase),
             __atomic_load_n(&touchLatencyFailed, __ATOMIC_RELAXED), __atomic_load_n(&touchLatencyUntracked, __ATOMIC_RELAXED),
             __atomic_load_n(&touchLatencyUnmatched, __ATOMIC_RELAXED), __atomic_load_n(&touchLatencyRetireMiss, __ATOMIC_RELAXED));
    bp_line_bg(&touchLatencyPanel, Touch27StageCount + 1, swaps, 0xffffff, 0x202020);
    const unsigned statusLines[] = {2, 8};
    for (unsigned i = 0; i < sizeof(statusLines) / sizeof(statusLines[0]); ++i) {
        char row[BP_COLS];
        if (muyu_touch27_status(row, sizeof(row), statusLines[i]))
            bp_line_bg(&touchLatencyPanel, Touch27StageCount + 2 + i, row, 0xffffff, 0x202020);
    }
    char firstCopy[24];
    touchLatencyTime(firstCopy, sizeof(firstCopy), __atomic_load_n(&touchLatencyFirstCopy, __ATOMIC_RELAXED), start);
    snprintf(heading, sizeof(heading), "Arm to first copy: %s uncorrelated=%u full g/r=%u/%u", firstCopy,
             __atomic_load_n(&touchLatencyTrace.uncorrelated, __ATOMIC_RELAXED),
             __atomic_load_n(&touchLatencyTrace.gestureOverflow, __ATOMIC_RELAXED),
             __atomic_load_n(&touchLatencyTrace.requestOverflow, __ATOMIC_RELAXED));
    bp_line_bg(&touchLatencyPanel, 13, heading, 0xffffff, 0x202020);
    drawTouchLatencyTimeline(start, page);
    __asm__ volatile("dsb sy" ::: "memory");
}

static bp_display touchStatusPanel;
static IOWorkLoop *touchStatusLoop;
static unsigned touchStatusFrame;
static unsigned touchStatusTick;

// Both callers hold the display work-loop gate. A completed copy replaces
// these rows even if their text has not changed.
static void drawTouchStatus() {
    const unsigned frame = __atomic_load_n(&logoStatusFrames, __ATOMIC_ACQUIRE);
    if (!frame) return;
    if (frame != touchStatusFrame) {
        memset(touchStatusPanel.colors, 0, sizeof(touchStatusPanel.colors));
        touchStatusFrame = frame;
    }
    char row[BP_COLS];
    uint64_t ns;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    snprintf(row, sizeof(row), "TOUCH LIVE t=%us draw=%u frames=%u",
             unsigned(ns / 1000000000ULL), ++touchStatusTick, frame);
    bp_line_bg(&touchStatusPanel, 3, row, 0x00ffffff, 0x00202020);
    const bool started = muyu_touch27_status(row, sizeof(row), 7);
    bp_line_bg(&touchStatusPanel, 0, started ? row : "TOUCH DIAGNOSTICS waiting for driver", 0x00ffffff, 0x00202020);
    if (muyu_touch27_status(row, sizeof(row), 2))
        bp_line_bg(&touchStatusPanel, 1, row, 0x00ffffff, 0x00202020);
    if (muyu_touch27_status(row, sizeof(row), 8))
        bp_line_bg(&touchStatusPanel, 2, row, 0x00ffffff, 0x00202020);
    if (muyu_touch27_status(row, sizeof(row), 9))
        bp_line_bg(&touchStatusPanel, 4, row, 0x00ffffff, 0x00202020);
    __asm__ volatile("dsb sy" ::: "memory");
}

static void touchStatusWorker(void *arg, wait_result_t) {
    auto *display = static_cast<IOService *>(arg);
    auto *loop = __atomic_load_n(&touchStatusLoop, __ATOMIC_ACQUIRE);
    while (!display->isInactive()) {
        loop->runAction([](OSObject *owner, void *, void *, void *, void *) -> IOReturn {
            if (!static_cast<IOService *>(owner)->isInactive()) drawTouchStatus();
            return kIOReturnSuccess;
        }, display);
        IOSleep(2000);
    }
    thread_terminate_self();
}

static void logoStatusWorker(void *, wait_result_t) {
    static bp_display panel;
    if (!bindLogoStatusPanel(panel)) {
        thread_terminate_self();
        return;
    }
    unsigned previous = 0;
    unsigned quiet = 0;
    constexpr unsigned period = 5;
    char focus[32] = {};
    PE_parse_boot_argn("boot-ui-focus", focus, sizeof(focus));
    focus[sizeof(focus) - 1] = 0;
    const unsigned until = logoUiHistoryEnabled() ? 480 : (!strcmp(focus, "lsd") ? 300 : 180);
    for (unsigned seconds = period; seconds <= until; seconds += period) {
        IOSleep(period * 1000);
        const unsigned frames = __atomic_load_n(&logoStatusFrames, __ATOMIC_ACQUIRE);
        if (frames != previous) {
            previous = frames;
            quiet = 0;
            // A new frame overwrote the overlay; discard the renderer's row cache.
            memset(panel.colors, 0, sizeof(panel.colors));
            continue;
        }
        quiet += period;
        if (quiet < (frames ? 20u : 30u)) continue;
        char rows[6][BP_COLS];
        if (frames)
            snprintf(rows[0], sizeof(rows[0]), "MUYU LOGO STATUS  t=%us  no new frame for >=%us", seconds, quiet);
        else
            snprintf(rows[0], sizeof(rows[0]), "MUYU LOGO STATUS  t=%us  first frame pending", seconds);
        snprintf(rows[1], sizeof(rows[1]), "GOP %ux%u row=%u  frames=%u  retired=%u",
            panel.width, panel.height, panel.stride, frames, unsigned(native_legacy_retirement_calls));
        snprintf(rows[2], sizeof(rows[2]), "swap ok=%u rejected=%u last=%u  transfers=%u last=0x%x",
            unsigned(native_legacy_swap_accepted_count), unsigned(native_legacy_swap_rejected_count),
            unsigned(native_legacy_rej_reason), unsigned(native_legacy_transfer_calls), unsigned(native_legacy_transfer_status));
        snprintf(rows[3], sizeof(rows[3]), "PID1 in process table=%s", liveLogoProcess(1) ? "yes" : "no");
        const char *names[] = {"backboardd", "SpringBoard"};
        for (unsigned i = 0; i < 2; ++i) {
            int last, exited;
            unsigned status, reason;
            uint64_t code;
            muyu_logo_process_snapshot(i, &last, &exited, &status, &reason, &code);
            snprintf(rows[i + 4], sizeof(rows[i + 4]), "%s exec=%d last-exec-pid-live=%d exit=%d status=%x reason=%u/%llx",
                names[i], last, liveLogoProcess(last), exited, status, reason, static_cast<unsigned long long>(code));
        }
        // Avoid drawing over active presentation. This is diagnostic only and never blocks a swap.
        if (__atomic_load_n(&logoStatusFrames, __ATOMIC_ACQUIRE) != frames) continue;
        for (unsigned i = 0; i < 6; ++i) bp_line_bg(&panel, i, rows[i], 0x00ffffff, 0x00202020);
        char input[BP_COLS];
        if (muyu_buttons27_status(input, sizeof(input), 0)) {
            bp_line_bg(&panel, 6, input, 0x00ffffff, 0x00202020);
            for (unsigned i = 1; i < 3; ++i) {
                if (muyu_buttons27_status(input, sizeof(input), i))
                    bp_line_bg(&panel, 6 + i, input, 0x00ffffff, 0x00202020);
            }
        } else {
            drawLogoDetails(panel);
        }
        __asm__ volatile("dsb sy" ::: "memory");
    }
    thread_terminate_self();
}

extern "C" unsigned muyu_touch27_display_frames(void) {
    // The displayTrace path still fills logoStatusFrames; independent of it,
    // the always-incremented transfer count is enough to release the touch
    // worker after a real frame. This avoids changing the transfer hot path.
    return native_legacy_transfer_calls ? native_legacy_transfer_calls : __atomic_load_n(&logoStatusFrames, __ATOMIC_ACQUIRE);
}

static void startLogoStatus() {
    unsigned enabled = 0;
    if (!displayTrace || !PE_parse_boot_argn("muyu-logo-status", &enabled, sizeof(enabled)) || enabled != 1) return;
    unsigned touch = 0;
    thread_t worker = nullptr;
    kern_return_t result;
    if (PE_parse_boot_argn("muyu-touch-drv", &touch, sizeof(touch)) && touch == 1) {
        auto *loop = activeLegacyDisplay->getWorkLoop();
        if (!loop || !bindLogoStatusPanel(touchStatusPanel)) {
            IOLog("Muyu display: touch status panel unavailable\n");
            return;
        }
        if (touchStatusPanel.scale > 2) touchStatusPanel.scale = 2;
        __atomic_store_n(&touchStatusLoop, loop, __ATOMIC_RELEASE);
        result = kernel_thread_start(touchStatusWorker, activeLegacyDisplay, &worker);
    } else {
        result = kernel_thread_start(logoStatusWorker, nullptr, &worker);
    }
    if (result == KERN_SUCCESS) thread_deallocate(worker);
    else {
        IOLog("Muyu display: Logo status worker failed to start\n");
        return;
    }
    if (kernel_thread_start(logoProcessWorker, nullptr, &worker) == KERN_SUCCESS) thread_deallocate(worker);
    else IOLog("Muyu display: Logo process worker failed to start\n");
}

void muyu_display_trace_family(int status) {
    unsigned enabled = 0;
    displayTrace = PE_parse_boot_argn("muyu-display-trace", &enabled, sizeof(enabled)) && enabled == 1;
    if (displayTrace) {
        muyu_set_display_method_trace(muyu_display_method_trace);
        printf("Muyu display: IOMobileGraphicsFamily load=%d\n", status);
    }
}

bool native_legacy_prepare_scanout(void) {
    native_legacy_prepare_calls=native_legacy_prepare_calls+1;
    // This defconfig has no boot progress renderer sharing the scanout buffer.
    if (displayTrace && !displayConsoleReleased && !displayTransferSucceeded) {
        printf("Muyu display: releasing text console for GOP transfer\n");
        PE_initialize_console(nullptr, kPEDisableScreen);
        displayConsoleReleased = true;
    }
    return true;
}
// Every exit of the display probes passes here. A probe that did not publish the display (stage 10) says where it stopped, once
// per exit: without the display the OS finds no framebuffer, and the stage is otherwise visible only in memory.
__attribute__((noinline)) void native_legacy_display_checkpoint(void) {
    __asm__ volatile("" ::: "memory");
    if(native_legacy_stage==10)return;
    IOLog("NativeLegacyDisplay: not published: stage %u meta %d init %u surface %d/%u probe %u start %u dt %u scale %d\n",
          native_legacy_stage,native_legacy_meta_status,native_legacy_init_result,native_legacy_surface_status,
          native_legacy_surface_found,native_legacy_probe_match,native_legacy_start_result,native_legacy_dt_attached,
          native_legacy_unit_scale_status);
}
__attribute__((noinline)) void native_legacy_gop_mapping_checkpoint(void) {__asm__ volatile("" ::: "memory");}
__attribute__((noinline)) void native_legacy_client_checkpoint(void) {__asm__ volatile("" ::: "memory");}
void native_legacy_pm_observed(unsigned stage,IOReturn status,unsigned long ordinal) {
    native_legacy_pm_stage=stage;native_legacy_pm_status=status;native_legacy_pm_ordinal=(uint32_t)ordinal;
    native_legacy_pm_calls=native_legacy_pm_calls+1;
    if(stage==3)native_legacy_pm_callbacks=native_legacy_pm_callbacks+1;
}
__attribute__((noinline)) void native_legacy_swap_validation_checkpoint(bool,unsigned,const void *,const void *) {__asm__ volatile("" ::: "memory");}
// Last rejected swap request, copied from the original request layout the validator reads (offsets
// qualified in NativeLegacyDisplay::validateSwap). Observation only; nothing here changes the verdict.
volatile uint64_t native_legacy_rej_surfaces[4];
volatile uint32_t native_legacy_rej_state[3],native_legacy_rej_options[3],native_legacy_rej_size[2],native_legacy_rej_rects[2][4];
char native_legacy_rej_class[32];
volatile uint64_t native_legacy_rej_surface[7];   // width, height, format, planes, stride, allocation, descriptor bytes of the last rejected surface
void native_legacy_surface_rejected(uint64_t width,uint64_t height,uint32_t format,uint32_t planes,uint64_t stride,uint64_t allocation,uint64_t bytes) {
    native_legacy_rej_surface[0]=width;native_legacy_rej_surface[1]=height;native_legacy_rej_surface[2]=format;native_legacy_rej_surface[3]=planes;
    native_legacy_rej_surface[4]=stride;native_legacy_rej_surface[5]=allocation;native_legacy_rej_surface[6]=bytes;
}
static void recordRejectedSwap(unsigned reason,const void *request,const void *surface) {
    const unsigned char *bytes=reinterpret_cast<const unsigned char *>(request);
    if(!bytes)return;
    native_legacy_rej_reason=reason;
    uint64_t surfaces[4]={};memcpy(surfaces,bytes+kRequestSurfaces,sizeof(surfaces));
    for(unsigned i=0;i<4;++i)native_legacy_rej_surfaces[i]=surfaces[i];
    for(unsigned i=0;i<3;++i){uint32_t a=0,b=0;memcpy(&a,bytes+kRequestMasks+4*i,4);memcpy(&b,bytes+kRequestOptions+4*i,4);
        native_legacy_rej_state[i]=a;native_legacy_rej_options[i]=b;}
    uint32_t w=0,h=0;memcpy(&w,bytes+kRequestDims,4);memcpy(&h,bytes+kRequestDims+4,4);native_legacy_rej_size[0]=w;native_legacy_rej_size[1]=h;
    const unsigned rectOffsets[2]={kRequestRect0,kRequestRect1};
    for(unsigned r=0;r<2;++r){uint32_t rect[4]={};memcpy(rect,bytes+rectOffsets[r],sizeof(rect));
        for(unsigned i=0;i<4;++i)native_legacy_rej_rects[r][i]=rect[i];}
    char name[32]={};
    if(surface){const OSObject *object=reinterpret_cast<const OSObject *>(surface);
        const OSMetaClass *meta=object->getMetaClass();const char *cls=meta?meta->getClassName():nullptr;
        if(cls)strlcpy(name,cls,sizeof(name));}
    memcpy(native_legacy_rej_class,name,sizeof(name));
}
// Content statistics of presented frames (copy = kind 0, blank fill = kind 1): the first 32 are kept, with the time
// in seconds since the first frame. A per-frame record shows the animation cadence and when the OS blanks the panel.
#define NATIVE_LEGACY_FRAMES 32
volatile uint32_t native_legacy_frame_count;
volatile uint32_t native_legacy_frame_kind[NATIVE_LEGACY_FRAMES];
volatile uint32_t native_legacy_frame_time[NATIVE_LEGACY_FRAMES];
volatile uint64_t native_legacy_frame_stats[NATIVE_LEGACY_FRAMES][5];
static uint64_t frameEpoch;
void native_legacy_frame_observed(unsigned kind,uint64_t count,uint64_t minx,uint64_t miny,uint64_t maxx,uint64_t maxy) {
    uint32_t n=native_legacy_frame_count;
    uint64_t now,frequency;
    __asm__ volatile("isb\n\tmrs %0, cntpct_el0":"=r"(now));__asm__ volatile("mrs %0, cntfrq_el0":"=r"(frequency));
    if(!frameEpoch)frameEpoch=now;
    if(n<NATIVE_LEGACY_FRAMES) {
        native_legacy_frame_kind[n]=kind;
        native_legacy_frame_time[n]=frequency?(uint32_t)((now-frameEpoch)/frequency):0;
        native_legacy_frame_stats[n][0]=count;native_legacy_frame_stats[n][1]=minx;native_legacy_frame_stats[n][2]=miny;
        native_legacy_frame_stats[n][3]=maxx;native_legacy_frame_stats[n][4]=maxy;
    }
    native_legacy_frame_count=n+1;
    if(n<NATIVE_LEGACY_FRAMES)
        printf("muyu-fb: frame %u kind %u: %llu lit pixels in (%llu,%llu)-(%llu,%llu)\n",n,kind,count,minx,miny,maxx,maxy);
}
volatile uint32_t native_legacy_frame_colors[8][4];
volatile uint64_t native_legacy_frame_color_counts[8][4],native_legacy_frame_color_other[8];
// Called right after the matching native_legacy_frame_observed(); fills slot count-1 (or the blank slot).
void native_legacy_frame_colors_observed(const uint32_t *colors,const uint64_t *counts,uint64_t other) {
    uint32_t n=native_legacy_frame_count;
    if(!n || n>8)return;   // dominant colours are kept for the first eight frames only
    n-=1;
    for(unsigned i=0;i<4;++i){native_legacy_frame_colors[n][i]=colors[i];native_legacy_frame_color_counts[n][i]=counts[i];}
    native_legacy_frame_color_other[n]=other;
}
// The life of every accepted swap, from the kernel's side: validated (the client submitted it), offered to the GPU copy (or started on the CPU),
// and retired. Times are microseconds since boot; the last 64 are kept.
struct SwapEvent {uint64_t submitted,offered,done;uint32_t number;};
static SwapEvent swapEvents[64];static uint32_t swapEventCount;
extern "C" void native_legacy_swap_stage(unsigned stage) {
    uint64_t nanoseconds;
    absolutetime_to_nanoseconds(mach_absolute_time(), &nanoseconds);
    const uint64_t now = nanoseconds / 1000;
    uint32_t total=swapEventCount;
    if(stage==0) {
        SwapEvent &e=swapEvents[total%64];e={now,0,0,total+1};swapEventCount=total+1;return;
    }
    uint32_t first=total>64?total-64:0;
    for(uint32_t i=first;i<total;++i) {
        SwapEvent &e=swapEvents[i%64];
        if(stage==1 && !e.offered && !e.done){e.offered=now;return;}
        if(stage==2 && !e.done){e.done=now;if(!e.offered)e.offered=now;return;}
    }
}
extern "C" unsigned native_legacy_swap_timeline(char *out,unsigned cap) {
    unsigned at=0;out[0]=0;
    uint32_t total=swapEventCount,first=total>40?total-40:0;
    for(uint32_t i=first;i<total && at+90<cap;++i) {
        const SwapEvent &e=swapEvents[i%64];
        uint64_t previous=i>first?swapEvents[(i-1)%64].submitted:e.submitted;
        at+=snprintf(out+at,cap-at,"W%u t=%llu.%03llus +%llums offer=%lldms done=%lldms\n",e.number,(unsigned long long)(e.submitted/1000000),
            (unsigned long long)((e.submitted/1000)%1000),(unsigned long long)((e.submitted-previous)/1000),
            e.offered?(long long)((e.offered-e.submitted)/1000):-1LL,e.done?(long long)((e.done-e.submitted)/1000):-1LL);
    }
    return at;
}
// The display refresh tick (NativeLegacyDisplay, vsync): vsync messages sent, arms, idle stops, late ticks, starts, refresh
// properties reported at that rate, and the rate.
static volatile uint64_t vsyncEvents[6];
static volatile unsigned vsyncHz;
// Each tick event while the diagnostic export holds a ring (BootDiagExport.c kernel.vsync.bin): (mach time << 3) | event, events as above
// (0 armed, 1 sent, 2 idle stop, 3 late, 4 started, 5 refresh reported). native_legacy_vsync_count counts every one.
extern "C" {uint64_t *native_legacy_vsync_ring;volatile uint32_t native_legacy_vsync_count;}
void native_legacy_vsync_observed(unsigned event,unsigned hz) {
    if(event<6)vsyncEvents[event]=vsyncEvents[event]+1;
    vsyncHz=hz;
    if(uint64_t *ring=native_legacy_vsync_ring) {
        const uint32_t n=__atomic_fetch_add(&native_legacy_vsync_count,1u,__ATOMIC_RELAXED);
        ring[n&65535]=(mach_absolute_time()<<3)|(event&7);
    }
}
extern "C" unsigned native_legacy_prepare_report(char *out,unsigned cap) {
    return (unsigned)snprintf(out,cap,"prepare calls=%u vsync hz=%u sent=%llu arms=%llu idle=%llu late=%llu start=%llu refresh=%llu",
        native_legacy_prepare_calls,vsyncHz,(unsigned long long)vsyncEvents[1],(unsigned long long)vsyncEvents[0],
        (unsigned long long)vsyncEvents[2],(unsigned long long)vsyncEvents[3],(unsigned long long)vsyncEvents[4],(unsigned long long)vsyncEvents[5]);
}

// The GOP configuration submits no GPU work and exposes no DPU mapping.
// The kernel linker requires definitions even for the presenter's weak imports.
extern "C" __attribute__((weak)) int native_gpu_trace_enabled(void) { return 0; }
extern "C" __attribute__((weak)) void native_gpu_trace_record(uint32_t, uint32_t, const uint64_t *, uint32_t) {}
extern "C" {
volatile uint32_t native_ufs_dpu_state = 0;
uint32_t native_ufs_dpu_map(unsigned, const uint64_t *, unsigned) { return 0; }
__attribute__((weak)) bool native_adreno_fences_detail(uint32_t *submitted, uint32_t *retired, uint32_t *) {
    *submitted = 0;
    *retired = 0;
    return true;
}
__attribute__((weak)) bool native_adreno_fences(uint32_t *submitted, uint32_t *retired) {
    return native_adreno_fences_detail(submitted, retired, nullptr);
}
}
void native_legacy_swap_validation_observed(bool accepted,unsigned reason,const void *request,const void *surface) {
    touchLatencyValidate(accepted, request);
    if(accepted)native_legacy_swap_stage(0);
    if(accepted)native_legacy_swap_accepted_count=native_legacy_swap_accepted_count+1;
    else {native_legacy_swap_rejected_count=native_legacy_swap_rejected_count+1;recordRejectedSwap(reason,request,surface);}
    native_legacy_swap_validation_calls=native_legacy_swap_validation_calls+1;
    native_legacy_swap_validation_result=accepted;native_legacy_swap_validation_reason=reason;
    native_legacy_swap_request=(uintptr_t)request;native_legacy_swap_surface=(uintptr_t)surface;
    if (displayTrace && native_legacy_swap_validation_calls <= 4) {
        printf("Muyu display: swap %u accepted=%u reason=%u\n",
            native_legacy_swap_validation_calls, unsigned(accepted), reason);
    }
    native_legacy_swap_validation_checkpoint(accepted,reason,request,surface);
}
// Time of the pixel copy into the scanout buffer (counter ticks): swaps completed, last/maximum/sum, for the banner.
volatile uint64_t native_legacy_copy_n,native_legacy_copy_last,native_legacy_copy_max,native_legacy_copy_sum,native_legacy_copy_bytes_last,native_legacy_copy_bytes_sum;
void native_legacy_copy_timing_observed(uint64_t ticks,uint64_t bytes) {
    native_legacy_copy_bytes_last=bytes;native_legacy_copy_bytes_sum=native_legacy_copy_bytes_sum+bytes;
    native_legacy_copy_n=native_legacy_copy_n+1;native_legacy_copy_last=ticks;native_legacy_copy_sum=native_legacy_copy_sum+ticks;
    if(ticks>native_legacy_copy_max)native_legacy_copy_max=ticks;
    if(native_legacy_copy_n<=32) {
        uint64_t frequency;__asm__ volatile("mrs %0, cntfrq_el0":"=r"(frequency));
        printf("muyu-fb: copy %u: %llu bytes in %llu us\n",(unsigned)native_legacy_copy_n,bytes,frequency?ticks*1000000/frequency:0);
    }
    // The pinned GOP backend does not issue this callback for a black fill.
    if (bytes && __atomic_load_n(&s0Enabled, __ATOMIC_ACQUIRE) && s0Loop->inGate()) s0CopyObserved = true;
}
__attribute__((noinline)) void native_legacy_transfer_observed(IOReturn status,const void *request,uint64_t bytes) {
    native_legacy_transfer_calls=native_legacy_transfer_calls+1;
    touchLatencyTransfer(status,request);
    if(status==kIOReturnSuccess) { native_legacy_swap_stage(2); touchLatencyPresent(); muyu_s0_cpu_present(); }
    native_legacy_transfer_status=status;native_legacy_transfer_request=(uintptr_t)request;native_legacy_transfer_bytes=bytes;
    if (displayTrace) {
        if (status == kIOReturnSuccess) {
            displayTransferSucceeded = true;
            __atomic_add_fetch(&logoStatusFrames, 1, __ATOMIC_RELEASE);
            auto *loop = __atomic_load_n(&touchStatusLoop, __ATOMIC_ACQUIRE);
            if (loop && loop->inGate()) drawTouchStatus();
        } else if (displayConsoleReleased && !displayTransferSucceeded) {
            // Preserve the diagnostic panel on failed transfers until the first successful swap.
            PE_initialize_console(nullptr, kPEEnableScreen);
            displayConsoleReleased = false;
        }
    }
    if (displayTrace && native_legacy_transfer_calls <= 4) {
        printf("Muyu display: transfer %u status=0x%x bytes=%llu\n",
            native_legacy_transfer_calls, unsigned(status), static_cast<unsigned long long>(bytes));
    }
}
bool native_legacy_gpu_offer(void *display,IOMemoryDescriptor *memory,uint64_t stride,uint32_t width,uint32_t height,uint32_t format) {
    return gpuHandoffPresenter && native_gop_gpu_offer(gpuHandoffPresenter,display,memory,stride,width,height,format);
}
void native_legacy_gpu_fallback_observed(int) {}
__attribute__((noinline)) void native_legacy_retirement_observed(IOService *display) {
    const unsigned char *bytes=reinterpret_cast<const unsigned char *>(display);
    uint64_t current=0,pending=0;
    memcpy(&current,bytes+kLegacyCurrentSwap,8);memcpy(&pending,bytes+kLegacyPendingHead,8);
    native_legacy_retired_current=current;native_legacy_retired_pending=pending;
    native_legacy_retirement_calls=native_legacy_retirement_calls+1;
}
// The display object's properties as they are now (the registration copy above predates setDisplayRefreshProperties and the rest): for the
// UFS log. Returns the bytes written (NUL-terminated).
extern "C" unsigned native_legacy_properties_now(char *out,unsigned cap) {
    if(!out || !cap)return 0;
    out[0]=0;
    IOService *display=reinterpret_cast<IOService *>(native_legacy_object);
    if(!display)return 0;
    OSSerialize *xml=OSSerialize::withCapacity(8192);
    unsigned size=0;
    if(xml && display->serializeProperties(xml)) {
        size=xml->getLength();if(size>=cap)size=cap-1;
        memcpy(out,xml->text(),size);out[size]=0;
    }
    OSSafeReleaseNULL(xml);
    return size;
}
void native_legacy_registration_observed(IOService *display) {
    native_legacy_registration_calls=native_legacy_registration_calls+1;
    OSSerialize *xml=OSSerialize::withCapacity(2048);
    if(xml && display->serializeProperties(xml)) {
        unsigned size=xml->getLength();if(size>=sizeof(native_legacy_properties))size=sizeof(native_legacy_properties)-1;
        memcpy(native_legacy_properties,xml->text(),size);native_legacy_properties[size]=0;native_legacy_properties_length=size;
    }
    OSSafeReleaseNULL(xml);
}
void native_legacy_client_enter(task_t task,uint32_t type) {
    native_legacy_client_calls=native_legacy_client_calls+1;native_legacy_client_task=(uintptr_t)task;
    native_legacy_client_type=type;native_legacy_client_pid=task?proc_pid((proc_t)get_bsdtask_info(task)):0;
}
void native_legacy_client_observed(IOReturn status,IOUserClient *client) {
    native_legacy_client_status=status;native_legacy_client_object=(uintptr_t)client;
    if(client)strlcpy(native_legacy_client_class,client->getMetaClass()->getClassName(),sizeof(native_legacy_client_class));
    if (displayTrace && native_legacy_client_calls <= 8) {
        printf("Muyu display: client pid=%d type=%u status=0x%x class=%s\n",
            native_legacy_client_pid, native_legacy_client_type, unsigned(status), client ? native_legacy_client_class : "-");
    }
    native_legacy_client_checkpoint();
}
__attribute__((noinline)) bool native_legacy_gop_mapping_observed(IOService *object,IOMemoryMap *mapping,uint32_t width,uint32_t height) {
    if((uintptr_t)object!=native_legacy_object)panic("NativeLegacyDisplay: wrong mapping owner");
    native_legacy_gop_map=(uintptr_t)mapping;native_legacy_gop_virtual=mapping->getVirtualAddress();
    native_legacy_gop_physical=mapping->getPhysicalAddress();native_legacy_gop_bytes=mapping->getLength();
    native_legacy_gop_width=width;native_legacy_gop_height=height;
    native_legacy_gop_mapping_checkpoint();
    unsigned enabled=0;PE_parse_boot_argn("offline-legacy-unit-scale",&enabled,sizeof(enabled));
    if(!enabled)return true;
    native_legacy_unit_scale_calls=native_legacy_unit_scale_calls+1;native_legacy_unit_scale_status=1;
    unsigned phase=0;PE_parse_boot_argn("offline-legacy-phase",&phase,sizeof(phase));
    PE_Video video={};
    // The value is the UI scale: logical points = actual scanout pixels / scale (1..3). It changes
    // only the published display-scale; the scanout copy still moves one actual pixel per pixel.
    if(enabled<1 || enabled>3 || phase!=4 || unitScaleChosen || PE_current_console(&video) ||
       video.v_width!=width || video.v_height!=height || video.v_rotate ||
       mapping->getPhysicalAddress()!=video.v_baseAddr)return false;
    // Explicit offline UI policy: `enabled` actual GOP scanout pixels per logical
    // point in each direction (1 = native pixels). This is not physical pixel density,
    // panel timing, an Apple device identity or a synthesized mode list.
    unitScaleChosen=IORegistryEntry::fromPath("/chosen",gIODTPlane);
    if(!unitScaleChosen || !publishOrMatchWord(unitScaleChosen,"display-scale",enabled,unitScaleAdded) ||
       !publishOrMatchWord(unitScaleChosen,"display-rotation",video.v_rotate,unitRotationAdded)) {
        finishUnitScalePolicy(false);return false;
    }
    OSData *scale=OSDynamicCast(OSData,unitScaleChosen->getProperty("display-scale"));
    OSData *rotation=OSDynamicCast(OSData,unitScaleChosen->getProperty("display-rotation"));
    uint32_t actualScale=0,actualRotation=0;
    if(!scale || !rotation || scale->getLength()!=4 || rotation->getLength()!=4) {
        finishUnitScalePolicy(false);return false;
    }
    memcpy(&actualScale,scale->getBytesNoCopy(),4);memcpy(&actualRotation,rotation->getBytesNoCopy(),4);
    native_legacy_chosen_scale=actualScale;native_legacy_chosen_rotation=actualRotation;
    native_legacy_unit_scale_status=actualScale==enabled && actualRotation==video.v_rotate?0:2;
    if(native_legacy_unit_scale_status){finishUnitScalePolicy(false);return false;}
    return true;
}
__attribute__((noreturn,noinline)) void native_legacy_backend_guard(unsigned slot,void *object,void *caller) {
    native_legacy_guard_slot=slot;native_legacy_guard_object=(uintptr_t)object;native_legacy_guard_caller=(uintptr_t)caller;
    panic("NativeLegacyDisplay: leaf=%u caller=%llx stage=%u PM=%u swap=%u/%u copy=%08x bytes=%llu retire=%u",
      slot,(uint64_t)(uintptr_t)caller,native_legacy_stage,native_legacy_pm_stage,
      native_legacy_swap_validation_result,native_legacy_swap_validation_reason,
      (unsigned)native_legacy_transfer_status,native_legacy_transfer_bytes,native_legacy_retirement_calls);
}
void native_legacy_display_probe(void);
void native_legacy_display_probe(void) {
    // The registration path and optional original-userclient inspection both
    // reach this boot-thread entry. Run class constructors only once; a second
    // postModLoad would attempt to register the same metaclasses again.
    if(native_legacy_stage)return;
    native_legacy_stage=1;void *handle=OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if(!handle){native_legacy_display_checkpoint();return;}
    native_legacy_display_static_init();native_gop_presenter_static_init();native_legacy_meta_status=OSMetaClass::postModLoad(handle);
    if(native_legacy_meta_status){native_legacy_display_checkpoint();return;}
    PE_Video video={};native_legacy_stage=2;
    if(PE_current_console(&video) || !video.v_baseAddr || !video.v_width || !video.v_height || video.v_depth!=32
        || video.v_rotate || video.v_width>16384 || video.v_height>16384 || video.v_rowBytes<video.v_width*4
        || video.v_rowBytes>UINT64_MAX/video.v_height){native_legacy_display_checkpoint();return;}
    IOService *display=native_legacy_display_allocate();native_legacy_object=(uintptr_t)display;
    if(!display){native_legacy_display_checkpoint();return;}
    native_legacy_object_size=display->getMetaClass()->getClassSize();
    native_legacy_parent_match=(display->metaCast("IOMobileFramebufferLegacy") && display->metaCast("IOMobileFramebuffer") && display->metaCast("IOService"));
    native_legacy_stage=3;native_legacy_init_result=display->init();
    unsigned phase=1;PE_parse_boot_argn("offline-legacy-phase",&phase,sizeof(phase));
    if(native_legacy_init_result && phase==4) {
        // IOSurface matches the real IOBSD resource, published by bsd_autoconf.
        // Retain this actual object until that normal lifecycle boundary.
        pendingLegacyDisplay=display;return;
    }
    native_legacy_stage=7;display->release();native_legacy_released=1;native_legacy_stage=8;
    native_legacy_display_checkpoint();
}
extern void boot_log_tick(unsigned) __attribute__((weak_import));
// uke's Adreno power probe (package/GpuPowerProbe.cpp): sheng-gpu-power=<1..9>.
// Weak, so a build without the GPU branch's object still links.
extern void sheng_gpu_power_probe(void) __attribute__((weak_import));
extern void muyu_thermal_probe(void) __attribute__((weak_import));
extern void sheng_cpufreq_probe(void) __attribute__((weak_import));
// ADSP/PMIC GLINK power survey. sheng_adsp_probe is gated by adsp=2;
// sheng_battery_probe is gated by battery=1 or adsp=2. The power objects are
// built with MUYU_POWER_READ_ONLY=1.
extern void sheng_adsp_probe(void);
extern void sheng_battery_probe(void);
// Default framebuffer surface bring-up (offline-legacy-default-surface=1), from the accepted uke 27
// display path. The original Legacy class reads the platform enable byte at +0x1780 and, when set,
// creates a temporary surface at +0x1620 in slot 299. Only the absent platform driver ever installs
// the default surface at +0x1618, so adopt the created surface there and let the original slot
// 174/242 produce the IOSurfaceID and Mach port name. The region seed at +0x17c0 supplies the
// PurpleGfxMem allocation that the absent platform/GPU driver would otherwise provide; without it
// layout_buffers faults at 0xfffffff00578d110.
static void native_legacy_default_surface_state(IOService *display,unsigned mode) {
    const bool adopt=mode!=0;
    unsigned char *fb=reinterpret_cast<unsigned char *>(display);
    if(!fb)return;
    void *root=nullptr,*gate=nullptr,*workloop=nullptr,*surface=nullptr,*temp=nullptr,*region=nullptr;
    memcpy(&root,fb+0x1600,sizeof(root));
    memcpy(&gate,fb+0x1608,sizeof(gate));
    memcpy(&workloop,fb+0x1610,sizeof(workloop));
    memcpy(&surface,fb+0x1618,sizeof(surface));
    memcpy(&temp,fb+0x1620,sizeof(temp));
    memcpy(&region,fb+0x17c0,sizeof(region));
    uint32_t flag=fb[0x1780],width=0,height=0,format=0,planes=0,bpp=0,sid=0;
    memcpy(&width,fb+0x16b0,sizeof(width));
    memcpy(&height,fb+0x16b4,sizeof(height));
    memcpy(&format,fb+0x1700,sizeof(format));
    memcpy(&planes,fb+0x1704,sizeof(planes));
    memcpy(&bpp,fb+0x1708,sizeof(bpp));
    void *tempRegion=nullptr,*tempDescriptor=nullptr;
    if(temp) {
        memcpy(&sid,reinterpret_cast<unsigned char *>(temp)+0x10,sizeof(sid));
        memcpy(&tempRegion,reinterpret_cast<unsigned char *>(temp)+0x28,sizeof(tempRegion));
        memcpy(&tempDescriptor,reinterpret_cast<unsigned char *>(temp)+0x30,sizeof(tempDescriptor));
    }
    uint64_t tempDescriptorBytes=0,tempRegionBytes=0;
    if(tempDescriptor) tempDescriptorBytes=reinterpret_cast<IOMemoryDescriptor *>(tempDescriptor)->getLength();
    if(tempRegion) tempRegionBytes=reinterpret_cast<IOMemoryDescriptor *>(tempRegion)->getLength();
    // The adopted surface outlives the legacy display's stop: hold its memory descriptors so the
    // compositor's user mapping never points at freed pages (pmap_assert_free at the boot-log to UI
    // hand-off).
    if(tempRegion) reinterpret_cast<OSObject *>(tempRegion)->retain();
    if(tempDescriptor) reinterpret_cast<OSObject *>(tempDescriptor)->retain();
    IOLog("Muyu: display surface root=%p gate=%p wl=%p surface=%p temp=%p region=%p flag=%u dims=%ux%u mode=%08x/%u/%u sid=%u mem=%p desc=%p descbytes=%llu regionbytes=%llu debugger=%u\n",
        root,gate,workloop,surface,temp,region,(unsigned)flag,(unsigned)width,(unsigned)height,
        (unsigned)format,(unsigned)planes,(unsigned)bpp,(unsigned)sid,tempRegion,tempDescriptor,
        (unsigned long long)tempDescriptorBytes,(unsigned long long)tempRegionBytes,
        (unsigned)PE_i_can_has_debugger(NULL));
    uint32_t fields[16]={};
    if(temp) for(unsigned k=0;k<16;++k) memcpy(&fields[k],reinterpret_cast<unsigned char *>(temp)+0x60+4*k,4);
    PE_Video gop={};PE_current_console(&gop);
    IOLog("Muyu: surface fields +60 %08x %08x %08x %08x %08x %08x %08x %08x +80 %08x %08x %08x %08x %08x %08x %08x %08x gop=%ux%u rb=%u d=%u\n",
        fields[0],fields[1],fields[2],fields[3],fields[4],fields[5],fields[6],fields[7],
        fields[8],fields[9],fields[10],fields[11],fields[12],fields[13],fields[14],fields[15],
        (unsigned)gop.v_width,(unsigned)gop.v_height,(unsigned)gop.v_rowBytes,(unsigned)gop.v_depth);
    if(adopt && !surface && temp) {
        ((OSObject *)temp)->retain();
        memcpy(fb+0x1618,&temp,sizeof(temp));
        IOLog("Muyu: display surface adopted surface=%p sid=%u\n",temp,(unsigned)sid);
    }
    if(temp) {
        uint64_t allocation=0;
        memcpy(&allocation,reinterpret_cast<unsigned char *>(temp)+0x90,8);
        IOLog("Muyu: surface allocation %llu\n",(unsigned long long)allocation);
    }
    if(temp && region && mode==2 && tempDescriptor!=region) {
        OSObject *mapping=reinterpret_cast<OSObject *>(region);
        mapping->retain();
        memcpy(reinterpret_cast<unsigned char *>(temp)+0x30,&region,sizeof(region));
        IOLog("Muyu: surface mapping -> region %p bytes=%llu (mode 2)\n",region,
            (unsigned long long)reinterpret_cast<IOMemoryDescriptor *>(region)->getLength());
    }
}
// ported from the 17-line wiring: publish owned AppleKeyStore (sheng-aks)
extern void native_keystore_probe(void);
extern void uke_usb_probe(void) __attribute__((weak_import));

void native_legacy_display_late_probe(void);
void native_legacy_display_late_probe(void) {
    unsigned defaultSurface=0;
    PE_parse_boot_argn("offline-legacy-default-surface",&defaultSurface,sizeof(defaultSurface));
    // Start the UFS diagnostic log writer (BootLog.c, sheng-log=1). The old board probe called this
    // directly; the 27-line probe must do the same or the SHLOG001 window at the end of userdata is
    // never written. Weak, so a build without BootLog.c still links.
    if (&boot_log_tick) boot_log_tick(0);
    native_keystore_probe();
    if (&uke_usb_probe) uke_usb_probe();
    sheng_adsp_probe();
    if (&sheng_gpu_power_probe) sheng_gpu_power_probe();
    if (&sheng_cpufreq_probe) sheng_cpufreq_probe();
    if (&muyu_thermal_probe) muyu_thermal_probe();
    sheng_battery_probe();
    if (!native_legacy_stage) return;
    IOService *display=pendingLegacyDisplay;if(!display){native_legacy_display_checkpoint();return;}pendingLegacyDisplay=nullptr;
    native_legacy_surface_status=OSKextLoadKextWithIdentifier("com.apple.iokit.IOSurface");
    // The IOSurface root service: iOS and iPadOS name it IOCoreSurfaceRoot; macOS leaves it unnamed, so its name is its class,
    // IOSurfaceRoot. IONameMatch takes either.
    OSDictionary *matching=OSDictionary::withCapacity(1);
    {
        const OSObject *names[]={OSString::withCString("IOCoreSurfaceRoot"),OSString::withCString("IOSurfaceRoot")};
        OSArray *list=names[0] && names[1]?OSArray::withObjects(names,2):nullptr;
        if(!matching || !list || !matching->setObject(gIONameMatchKey,list))OSSafeReleaseNULL(matching);
        OSSafeReleaseNULL(list);
        for(const OSObject *name:names)if(name)name->release();
    }
    IOService *surface=matching?IOService::waitForMatchingService(matching,5000000000ULL):nullptr;
    native_legacy_surface_found=surface!=nullptr;OSSafeReleaseNULL(surface);OSSafeReleaseNULL(matching);
    PE_Video video={};
    if(!native_legacy_surface_status && native_legacy_surface_found && !PE_current_console(&video)
        && video.v_baseAddr && video.v_width && video.v_height && video.v_depth==32
        && !video.v_rotate && video.v_width<=16384 && video.v_height<=16384
        && video.v_rowBytes>=video.v_width*4 && video.v_rowBytes<=UINT64_MAX/video.v_height) {
        native_legacy_video_base=video.v_baseAddr;native_legacy_video_bytes=video.v_rowBytes*video.v_height;
        // A real firmware framebuffer resource, with addresses and extent
        // obtained from the actual GOP handoff. It has no invented compatible,
        // display list, panel timing, GPU/fence completion or vendor registers.
        // A plain service: an IOPlatformDevice expects the platform expert as its provider (compareName calls it), not the resources.
        native_legacy_stage=4;IOService *nub=new IOService;
        native_legacy_nub=(uintptr_t)nub;bool nubAttached=false,nubStarted=false,attached=false,started=false;
        IORegistryEntry *displayTreeParent=nullptr;bool dtAttached=false;
        IOService *parent=IOService::getResourceService();
        IODeviceMemory *memory=IODeviceMemory::withRange(video.v_baseAddr,video.v_rowBytes*video.v_height);
        OSArray *ranges=OSArray::withCapacity(1);
        if(nub && memory && ranges && parent && nub->init()) {
            ranges->setObject(memory);nub->setDeviceMemory(ranges);nub->setName("NativeGOPFramebuffer");
            nubAttached=nub->attach(parent);if(nubAttached)nubStarted=nub->start(parent);
            if(nubStarted) {
                // The original display family discovers its provider in the ADT plane.
                displayTreeParent=IORegistryEntry::fromPath("/arm-io",gIODTPlane);
                const char type[]="display-subsystem";OSData *data=OSData::withBytes(type,sizeof(type));
                if(displayTreeParent && data && nub->setProperty("device_type",data)) {
                    nub->setName("gop-display",gIODTPlane);dtAttached=nub->attachToParent(displayTreeParent,gIODTPlane);
                }
                OSSafeReleaseNULL(data);native_legacy_dt_attached=dtAttached;
                SInt32 score=0;native_legacy_probe_match=dtAttached && display->probe(nub,&score)==display;
                if(native_legacy_probe_match)attached=display->attach(nub);
                if(attached){
                    if(defaultSurface) {
                        unsigned char *fb=reinterpret_cast<unsigned char *>(display);
                        IOBufferMemoryDescriptor *region=
                            IOBufferMemoryDescriptor::withCapacity(0x2000000,kIODirectionOutIn);
                        uint32_t format=0x42475241,planes=1,bpp=4;
                        memset(fb+0x1700,0,0x70);
                        memcpy(fb+0x1700,&format,sizeof(format));
                        memcpy(fb+0x1704,&planes,sizeof(planes));
                        memcpy(fb+0x1708,&bpp,sizeof(bpp));
                        fb[0x1748]=0;
                        if(region) {
                            region->retain();
                            memcpy(fb+0x17c0,&region,sizeof(region));
                            fb[0x1780]|=1;
                            IOLog("Muyu: default surface region=%p bytes=%llu\n",
                                region,(unsigned long long)region->getLength());
                        } else {
                            IOLog("Muyu: default surface region allocation failed\n");
                        }
                    }
                    native_legacy_stage=5;started=display->start(nub);native_legacy_start_result=started;
                }
                if(started && defaultSurface)native_legacy_default_surface_state(display,defaultSurface);
                if(started) {
                    activeLegacyDisplay=display;activeGOPNub=nub;native_legacy_stage=10;
                    {
                        unsigned gpu=0;PE_parse_boot_argn("sheng-fb-gpu",&gpu,sizeof gpu);
                        if(gpu==1) {
                            // The original display code enumerates the display subsystem's children. The hand-off
                            // presenter must not be one of them: SpringBoard finds no display and crashes when the
                            // presenter is attached there (uke int-075/077). Attach it beside the resource service
                            // and point it at this nub only for the framebuffer memory.
                            IOService *handoff=native_gop_presenter_create();
                            IOService *home=IOService::getResourceService();
                            bool handoffAttached=false;
                            if(handoff && home)native_gop_presenter_set_source(handoff,nub);
                            if(handoff && home && handoff->init() && (handoffAttached=handoff->attach(home)) && handoff->start(home))gpuHandoffPresenter=handoff;
                            else {if(handoffAttached)handoff->detach(home);OSSafeReleaseNULL(handoff);}
                        }
                    }
                    finishUnitScalePolicy(true);
                    OSSafeReleaseNULL(ranges);OSSafeReleaseNULL(memory);OSSafeReleaseNULL(displayTreeParent);
                    IOLog("Muyu: iPadOS GOP framebuffer published (%llu x %llu, stride %llu)\n",
                          (unsigned long long)video.v_width,(unsigned long long)video.v_height,
                          (unsigned long long)video.v_rowBytes);
                    muyu_buttons27_start();
                    startLogoStatus();
                    startTouchLatency();
                    startS0Observation();
                    muyu_touch27_start();
                    sheng_backlight_probe();
                    muyu_buttons_probe();
                    if (&uke_sleep_probe) uke_sleep_probe();
                    return;
                }
            }
        }
        native_legacy_stage=6;finishUnitScalePolicy(false);
        if(started)display->stop(nub);if(attached)display->detach(nub);
        if(dtAttached)nub->detachFromParent(displayTreeParent,gIODTPlane);
        if(nubStarted)nub->stop(parent);if(nubAttached)nub->detach(parent);
        OSSafeReleaseNULL(ranges);OSSafeReleaseNULL(memory);OSSafeReleaseNULL(nub);
        OSSafeReleaseNULL(displayTreeParent);
    }
    native_legacy_stage=7;display->release();native_legacy_released=1;native_legacy_stage=8;
    native_legacy_display_checkpoint();
}
}
