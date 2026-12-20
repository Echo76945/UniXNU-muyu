// SPDX-License-Identifier: BSD-2-Clause-Patent
// SM8550 USB device controller behind Apple's own stack. The DWC3 programming model, endpoints, control transfers and everything
// above them (IOUSBDeviceFamily, AppleUSBDeviceMux, configd's USBDeviceConfiguration, lockdownd) stay the unchanged system parts:
// this class only supplies what an Apple SoC subclass of AppleUSBXDCI supplies, namely the register window, the interrupt, power
// and the PHY. Hardware facts come from mainline Linux: sm8550.dtsi, gcc-sm8550.c, dwc3-qcom.c, phy-snps-eusb2.c.
#include "OriginalUsbXdciABI.h"
#include "OriginalUsbXhciABI.h"
#include "QcomEusb2Phy.h"
#include "MuyuQmpUsb3.h"
#include "GeniI2c.h"
#include "UkeUsbBoard.h"
#include "QcomUcsi.h"
#include "QcomRpmh.h"
#include "AppsSmmuLock.h"
#include <IOKit/IOLib.h>
#include <kern/thread.h>
#include <kern/clock.h>
#include <pexpert/pexpert.h>
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOPlatformExpert.h>
extern "C" {
int armcpu_spi_attach(uint32_t, bool, void (*)(void *), void *, uint32_t *, uint64_t *);
int armcpu_spi_mask(uint32_t, bool);
bool sm8550_gcc_update32(volatile uint32_t *, uint32_t, uint32_t);
// [0] stage (negative: the step that failed), [1] GSNPSID, [2] GUID-free hardware parameter 0, [3] parameter 3, [4] parameter 7,
// [5] GDSC USB30, [6] GDSC PHY, [7] SMMU slot | bank << 16, [8] repeater status, [9] RPMh rails found, [10] VBUS override state,
// [11] interrupts, [12] powerOn calls, [13] powerOff calls, [14] controllerReset result, [15] DSTS at power on, [16] DCFG after
// reset, [17] GCTL after reset, [18] GUSB2PHYCFG after reset, [19] start result, [20] power state request result, [21] kext load result,
// with usb=2, every 2 s: [22] GSBUSCFG0, [23] GSBUSCFG1, [24] GUCTL1, [25] SMMU global fault, [26] DSTS, [27] DALEPENA,
// [28] GEVNTCOUNT, [29] DEPCMD of EP0 OUT, [30] bypass bank fault status, [31] GEVNTSIZ.
// [32] retimer: chip id | stage << 16, [33] QMP PCS status, [34] orientation GPIO, [35] VBUS changes | last value << 16,
// [44] role applied | wanted << 8 | core << 16, [45] role changes, [46] xHCI load << 16 | start, [47] USBCMD, [48] USBSTS, [49] [50] PORTSC 1 and 2,
// [51] HCSPARAMS1,
// [40] UCSI state | version << 16, [41] UCSI connector status, [42] CCI, [43] changes | errors << 16,
// [36] bit mask of the SuperSpeed link states seen (GDBGLTSSM bits 25:22), [37] GDBGLTSSM, [38] GUSB3PIPECTL, [39] cable test steps.
volatile uint32_t native_usb_stats[54];
}
namespace {
// The DWC3 global, device and OTG registers in the window Apple's class addresses: base + 0xc000.
constexpr uint64_t kCore = 0x0a600000, kAppleWindow = kCore + 0xc000, kQscratch = kCore + 0xf8800, kGcc = 0x100000, kTcsr = 0x1fd5000,
    kPhy = 0x088e3000, kSmmu = 0x15000000, kRsc = 0x17a20000, kCmdDb = 0x81c60000;
constexpr uint32_t kCmdDbSize = 0x20000, kIrq = 133 + 32, kSid = 0x40;
constexpr unsigned kOwnedTcs = 2;   // shared with the microphone rail under the same lock
struct Region {IOMemoryMap *map; volatile uint32_t *va;};
Region gGcc, gScratch, gPhy, gTcsrMap;
bool gSuperSpeed;
int gLaneOverride = -1;   // usb-ss-lane=0|1 forces the QMP lane; -1 follows usb0_phy_ps (gpio122)
void note(const char *text) {IOLog("[usb] %s\n", text);}
void stage(int value) {native_usb_stats[0] = (uint32_t)value; IOLog("[usb] stage=%d\n", value);}
bool mapRegion(Region &r, uint64_t pa, uint64_t bytes) {
    IODeviceMemory *d = IODeviceMemory::withRange(pa, bytes);
    r.map = d ? d->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;
    OSSafeReleaseNULL(d);
    r.va = r.map ? reinterpret_cast<volatile uint32_t *>(r.map->getVirtualAddress()) : nullptr;
    return r.va != nullptr;
}
void barrier() {__asm__ volatile("dsb sy" ::: "memory");}
bool waitBits(volatile uint32_t *reg, uint32_t mask, uint32_t value, unsigned ms) {
    for (unsigned i = 0; i < ms * 10; ++i) {
        if ((*reg & mask) == value) return true;
        IODelay(100);
    }
    return (*reg & mask) == value;
}
// Rails of the eUSB2 PHY, its repeater and the QMP PHY, the reference clock and the path to memory (dwc3-qcom usb-ddr).
bool powerRails() {
    uint8_t *db = static_cast<uint8_t *>(IOMallocData(kCmdDbSize));
    if (!db) return false;
    Region dbw = {}, rsc = {};
    bool ok = mapRegion(dbw, kCmdDb, kCmdDbSize) && mapRegion(rsc, kRsc, 0x10000);
    note(ok ? "rails: mapped" : "rails: map failed");
    if (ok) {
        for (uint32_t i = 0; i < kCmdDbSize; i += 4) {const uint32_t w = dbw.va[i / 4]; memcpy(db + i, &w, 4);}
        note("rails: db copied");
        const QcomRscLayout layout = qcom_rsc_layout(rsc.va[0]);
        note("rails: layout read");
        AppsSmmuLock guard;
        unsigned tcsSeq = 0;
        const uint32_t tcsBase = 0xd00 + layout.tcs_stride * kOwnedTcs;
        auto send = [&](uint32_t address, uint32_t value) {
            QcomRpmhWrite writes[16];
            const uint32_t status = rsc.va[(tcsBase + layout.status) / 4];
            const uint32_t control = rsc.va[(tcsBase + layout.control) / 4];
            if (tcsSeq < 6) IOLog("[usb] rsc #%u status=%08x control=%08x addr=%08x val=%08x\n", tcsSeq, status, control, address, value);
            const unsigned n = qcom_rpmh_active_request(&layout, kOwnedTcs, &address, &value, 1, writes, 16);
            for (unsigned i = 0; i < n; ++i) rsc.va[(0xd00 + writes[i].offset) / 4] = writes[i].value;
            barrier();
            const uint32_t cmdStatus = tcsBase + 0x40;   /* DRV major 3: command 0 status */
            uint32_t st = 0; unsigned polls = 0;
            for (; polls < 3000; ++polls) {
                st = rsc.va[cmdStatus / 4];
                if ((st & 0x10100u) == 0x10100u) break;
                IODelay(10);
            }
            if (tcsSeq < 6) IOLog("[usb] rsc #%u cmd status=%08x polls=%u\n", tcsSeq, st, polls);
            ++tcsSeq;
            const unsigned m = qcom_rpmh_finish(&layout, kOwnedTcs, writes, 16);
            for (unsigned i = 0; i < m; ++i) rsc.va[(0xd00 + writes[i].offset) / 4] = writes[i].value;
            barrier();
        };
        /* The USB rails of this board's live DT (2026-12-17): hsphy vdd ldob2 880 mV, hsphy vdda12 / ssphy core ldob4
           1200 mV, ssphy vdd ldob3 880 mV, plus the repeater/switch rails ldob7 1800 mV and ldob17 3075 mV (uke's
           Cliffs set).  The upstream SM8550 names (ldoe1/ldoe3/ldob15/ldob5/ldof3) are other PMIC rails here. */
        static const struct {const char *name; uint32_t mv;} rails[] = {
            {"ldob2", 880}, {"ldob4", 1200}, {"ldob7", 1800}, {"ldob17", 3075}, {"ldob3", 880}};
        for (unsigned i = 0; i < sizeof rails / sizeof rails[0] && ok; ++i) {
            QcomRpmhResource res;
            if (qcom_cmd_db_find(db, kCmdDbSize, rails[i].name, &res)) {
                IOLog("[usb] rail %s missing in cmd-db\n", rails[i].name);
                ok = false; break;
            }
            note(rails[i].name);
            send(res.address + 8, 7);
            send(res.address, rails[i].mv);
            send(res.address + 4, 1);
            note("rail sent");
            native_usb_stats[9] = native_usb_stats[9] | (1u << i);
        }
        QcomRpmhResource res;
        if (ok && !qcom_cmd_db_find(db, kCmdDbSize, "xo.lvl", &res)) send(res.address, 3); else ok = false;
        // SN2 carries qnm_aggre1_noc: vote = ceil(ceil(kBps * width / buswidth) * 1000 / unit), buswidth 16, 2500 MB/s peak.
        if (ok && !qcom_cmd_db_find(db, kCmdDbSize, "SN2", &res)) {
            uint32_t vote = 0x400;
            if (res.level_count >= 3 && (res.levels[0] | (uint32_t)res.levels[1] << 16) && res.levels[2]) {
                const uint64_t unit = res.levels[0] | (uint32_t)res.levels[1] << 16;
                const uint64_t x = (((2500000ull * res.levels[2] + 15) / 16) * 1000 + unit - 1) / unit;
                vote = x < 1 ? 1 : x > 0x3fff ? 0x3fff : (uint32_t)x;
            }
            send(res.address, 1u << 30 | 1u << 29 | vote << 14 | vote);
            native_usb_stats[9] = native_usb_stats[9] | 0x80000000u;
        } else ok = false;
    }
    if (dbw.map) dbw.map->release();
    if (rsc.map) rsc.map->release();
    IOFreeData(db, kCmdDbSize);
    return ok;
}
bool gdsc(uint32_t offset, unsigned statIndex) {
    volatile uint32_t *reg = gGcc.va + offset / 4;
    if (!sm8550_gcc_update32(reg, 1u, 1u << 11)) return false;   // SW_COLLAPSE off, RETAIN_FF_ENABLE on
    const bool ok = waitBits(reg, 0x80000000u, 0x80000000u, 100);
    native_usb_stats[statIndex] = *reg;
    return ok;
}
bool branch(uint32_t offset) {
    volatile uint32_t *reg = gGcc.va + offset / 4;
    if (!sm8550_gcc_update32(reg, 0, 1u)) return false;
    return waitBits(reg, 0x80000000u, 0, 100);
}
bool rcg(uint32_t cmd, uint32_t cfg) {
    volatile uint32_t *c = gGcc.va + cmd / 4;
    if ((c[1] & 0x71fu) == cfg) return true;
    c[1] = (c[1] & ~0x71fu) | cfg;
    barrier();
    c[0] = c[0] | 1u;
    barrier();
    return waitBits(c, 1u, 0, 10);
}
bool clocksAndResets() {
    // Cliffs (SM8635) USB2 clock path, as uke's UkeUsbBoard: core BCR 0x39000, QUSB2PHY_PRIM_BCR 0x12000, the five USB30
    // branch clocks, and the USB2 clock-reference gate in the tcsrcc at 0x1f40000 + 0xb1118 (the live DT's
    // clock-controller@1f40000).  The upstream SM8550 block wrote tcsr 0x1fd5118/0x1fd5108 instead, which is not
    // this SoC's clock controller.
    note("clocks: begin");
    volatile uint32_t *core = gGcc.va + 0x39000 / 4, *phy = gGcc.va + 0x12000 / 4;
    *core = *core | 1u; barrier(); IODelay(20);
    *core = *core & ~1u; barrier();
    note("clocks: core bcr pulsed");
    // Master 200 MHz from GPLL0/3 (0x105), mock UTMI 19.2 MHz from XO.
    if (!rcg(0x3902c, 1u << 8 | 5u)) {note("clocks: core rcg failed"); return false;}
    note("clocks: core rcg set");
    if (!branch(0x39088) || !branch(0x39018) || !branch(0x3908c) || !branch(0x39024) || !branch(0x39028)) {
        note("clocks: branch failed"); return false;
    }
    note("clocks: branches on");
    Region tcsr = {};
    if (!mapRegion(tcsr, 0x1ff1000, 0x1000)) {note("clocks: tcsr map failed"); return false;}
    const uint32_t before = tcsr.va[0x118 / 4];
    if (!(before & 1u)) tcsr.va[0x118 / 4] = before | 1u;
    IODelay(10);
    const uint32_t after = tcsr.va[0x118 / 4];
    IOLog("[usb] tcsr clkref before=%08x after=%08x\n", before, after);
    tcsr.map->release();
    note("clocks: tcsr clkref gate done");
    *phy = *phy | 1u; barrier(); IODelay(150);
    *phy = *phy & ~1u; barrier();
    note("clocks: phy bcr pulsed");
    return true;
}
// SPMI arbiter v7 of this board (spmi@c400000, EE 0): one byte through this EE's channels.
struct Spmi {
    volatile uint32_t *core, *cnfg, *obs, *chn;
    uint64_t obsBytes, chnBytes;
    int apid;
};
uint32_t spmiCmd(uint8_t op, uint8_t addr) {return (uint32_t)op << 27 | (uint32_t)addr << 4;}
bool spmiWait(volatile uint32_t *ch) {
    for (unsigned i = 0; i < 100; ++i) {
        const uint32_t status = ch[2];
        if (status) return status == 1;
        IODelay(10);
    }
    return false;
}
bool spmiRead(const Spmi &s, uint8_t addr, uint8_t *out) {
    volatile uint32_t *ch = s.obs + (0x20u * (uint32_t)s.apid) / 4;
    ch[0] = spmiCmd(1, addr);
    if (!spmiWait(ch)) return false;
    *out = (uint8_t)ch[6];
    return true;
}
bool spmiWrite(const Spmi &s, uint8_t addr, uint8_t value) {
    volatile uint32_t *ch = s.chn + (0x1000u * (uint32_t)s.apid) / 4;
    ch[4] = value;
    barrier();
    ch[0] = spmiCmd(0, addr);
    return spmiWait(ch);
}
// init powers it and tunes it; every call sets the mode: eusb2_repeater_set_mode, host forces the 19.2 MHz clock enable on.
bool repeater(bool init, bool host) {
    Region core = {}, cnfg = {}, obs = {}, chn = {};
    if (!mapRegion(core, 0xc400000, 0x3000) || !mapRegion(cnfg, 0xc42d000, 0x1000 * 2)) return false;
    Spmi s = {core.va, cnfg.va, nullptr, nullptr, 0, 0, -1};
    const uint32_t count = core.va[0x4 / 4] & 0x7ffu;
    for (uint32_t i = 0; i < count && i < 1024; ++i) {
        const uint32_t map = core.va[(0x2000 + 4 * i) / 4];
        if (((map >> 8) & 0xfffu) != 0x7fdu) continue;   // SID 7, peripheral 0xfd
        const int owner = (int)(cnfg.va[i] & 7u);
        if (s.apid < 0 || owner == 0) s.apid = (int)i;
    }
    bool ok = s.apid >= 0 && mapRegion(obs, 0xc440000, 0x20ull * (uint32_t)(s.apid + 1)) && mapRegion(chn, 0xc500000, 0x1000ull * (uint32_t)(s.apid + 1));
    note(ok ? "repeater: channels mapped" : (s.apid >= 0 ? "repeater: channel map failed" : "repeater: no spmi apid"));
    if (ok) {
        s.obs = obs.va; s.chn = chn.va;
        if (init) {
            ok = spmiWrite(s, kQcomRepeaterEnable, kQcomRepeaterEnableBit);
            note(ok ? "repeater: enable written" : "repeater: enable write failed");
            for (const auto &t : kQcomRepeaterTune) ok = ok && spmiWrite(s, t.offset, t.value);
            note(ok ? "repeater: tuned" : "repeater: tune failed");
        }
        const uint8_t force = host ? 1u << 6 : 0;   // F_CLK_19P2M_EN, V_CLK_19P2M_EN
        ok = ok && spmiWrite(s, kQcomRepeaterForceEn5, force) && spmiWrite(s, kQcomRepeaterForceVal5, force);
        note(ok ? "repeater: force written" : "repeater: force write failed");
        if (init) {
            IODelay(50);
            uint8_t status = 0;
            ok = ok && spmiRead(s, kQcomRepeaterStatus, &status);
            note("repeater: status read");
            native_usb_stats[8] = status | (uint32_t)s.apid << 16;
            ok = ok && (status & kQcomRepeaterOk);
        }
    }
    Region *regions[] = {&core, &cnfg, &obs, &chn};
    for (Region *r : regions) if (r->map) r->map->release();
    return ok;
}
void phyInit() {
    for (const auto &w : kQcomEusb2Init) {
        volatile uint32_t *reg = gPhy.va + w.offset / 4;
        *reg = (*reg & ~(uint32_t)w.mask) | w.value;
        barrier();
    }
}
// dwc3_qcom_select_utmi_clk (uke's selectUtmiClock): the UTMI clock is the core's PHY clock only while the QMP PHY is not
// running; with SuperSpeed the PHYCLOCK bits must be cleared so the core takes the QMP's PIPE clock.
void selectUtmiClock(bool useUtmi = true) {
    volatile uint32_t *cfg = gScratch.va + 0x8 / 4;
    *cfg = *cfg | 1u << 8; barrier(); IOSleep(1);
    const uint32_t utmiBits = 1u | 1u << 3;
    *cfg = (*cfg & ~utmiBits) | (useUtmi ? utmiBits : 0u); barrier(); IOSleep(1);
    *cfg = *cfg & ~(1u << 8); barrier();
}
// uke's restoreUkePipeClock: select PIPE (SuperSpeed) or UTMI, verify the readback, and fall back to USB 2 if PIPE cannot be selected.
bool restorePipeClock() {
    selectUtmiClock(!gSuperSpeed);
    const uint32_t sel = gScratch.va[0x8 / 4] & 0x109u;
    IOLog("[usb] ss: phyclock sel=%08x superspeed=%u\n", gScratch.va[0x8 / 4], gSuperSpeed);
    if (gSuperSpeed && sel != 0) {
        IOLog("[usb] ss: PIPE clock selection failed, returning to UTMI\n");
        gSuperSpeed = false;
        selectUtmiClock(true);
    }
    return (gScratch.va[0x8 / 4] & 0x109u) == (gSuperSpeed ? 0u : 9u);
}
void vbusOverride(bool on) {
    volatile uint32_t *ss = gScratch.va + 0x30 / 4, *hs = gScratch.va + 0x10 / 4;
    const uint32_t ssBits = 1u << 24, hsBits = 1u << 20 | 1u << 28;
    if (on) {*ss = *ss | ssBits; *hs = *hs | hsBits;} else {*ss = *ss & ~ssBits; *hs = *hs & ~hsBits;}
    barrier();
    native_usb_stats[10] = *hs;
}
// PS5169 retimer on i2c@a80000 (wrap 1 engine 0), address 0x28, reset GPIO 7 active low: the sequence of Linux ps5169.c for USB only.
uint32_t i2cRead(void *ctx, uint32_t reg) {return static_cast<volatile uint32_t *>(ctx)[reg / 4];}
void i2cWrite(void *ctx, uint32_t reg, uint32_t value) {static_cast<volatile uint32_t *>(ctx)[reg / 4] = value; barrier();}
bool i2cFinish(GeniI2c *bus, volatile uint32_t *se) {
    for (unsigned step = 0; step < 3; ++step) {
        for (unsigned i = 0; i < 2500; ++i) {
            const uint32_t status = se[GENI_M_IRQ_STATUS / 4];
            if (status) {
                if (status & GENI_M_TX_WATERMARK) se[GENI_TX_WATERMARK / 4] = 0;
                se[GENI_M_IRQ_CLEAR / 4] = status;
                const int result = geni_i2c_event(bus, status);
                if (result == GeniDone) return true;
                if (result == GeniFailed) return false;
            }
            IODelay(10);
        }
        const int result = geni_i2c_timeout(bus);
        if (result != GeniPending) return false;
    }
    return false;
}
// ---- Cliffs (SM8635) USB 3 board layer ---------------------------------------------------------
// Ported from uke's UkeUsbBoard.cpp / AppleARMBacklight.cpp for muyu's live DT (2026-12-18):
//   * USB-C switch is the WCD939x on GENI SE0 (i2c@a80000, qupv3_0_geni_se@ac0000, address 0x0e), reset on
//     TLMM gpio119 (ctl 0xf177000), supplies ldob7/ldob17; pins 52/53 (qup0_se0_l0/l1, ctl 0xf134000/0xf135000);
//   * port select is usb0_phy_ps on TLMM gpio122 (ctl 0xf17a000); the GPIO block starts at 0x0f100000, the DT
//     pinctrl@f000000 window plus REG_BASE 0x100000 (see TouchBoardMuyu.h);
//   * QMP combo PHY at 0x88e8000: tcsr gate 0x1ff1108, GCC 0x39060/0x39064/0x39068/0x3906c/0x39070/0x39074,
//     GDSC 0x50018 (cfg wait at 0x5001c bit 16, retain bit 11), resets 0x50008/0x50000, COM registers at
//     0x00..0x1c, PCS 0x1c00/0x1c14/0x1c40/0x1c44, and the board's own 167-entry init sequence (MuyuQmpUsb3.h).
// The upstream SM8550 code this replaces (PS5169 retimer on the same bus address, SM8550 QMP table, SM8550 TLMM page
// 0xf10b004) does not apply to this board.

bool wcdWrite(GeniI2c *bus, volatile uint32_t *se, uint8_t reg, uint8_t value) {
    return geni_i2c_start_write(bus, reg, value) == 0 && i2cFinish(bus, se);
}
bool wcdReadByte(GeniI2c *bus, volatile uint32_t *se, uint8_t reg, uint8_t *out) {
    if (geni_i2c_start_read(bus, reg) != 0 || !i2cFinish(bus, se)) return false;
    *out = bus->data;
    return true;
}
// WCD939x register space: page in register 0, then the low byte (uke's WcdRegmap).
bool wcdRead(GeniI2c *bus, volatile uint32_t *se, uint16_t reg, uint8_t *out) {
    return wcdWrite(bus, se, 0, (uint8_t)(reg >> 8)) && wcdReadByte(bus, se, (uint8_t)reg, out);
}
bool wcdUpdate(GeniI2c *bus, volatile uint32_t *se, uint16_t reg, uint8_t mask, uint8_t value) {
    uint8_t v = 0;
    const uint8_t addr = (uint8_t)reg;
    return wcdWrite(bus, se, 0, (uint8_t)(reg >> 8)) && wcdReadByte(bus, se, addr, &v) &&
           wcdWrite(bus, se, addr, (uint8_t)((v & ~mask) | value)) && wcdReadByte(bus, se, addr, &v) &&
           (v & mask) == value;
}
// GENI SE0 (0xa80000, qup0 se0, GPIO 52/53) as uke's backlight owner brings it up: pins, wrap0 clock votes,
// the engine RCG at 19.2 MHz TCXO /1, SE defaults and the I2C firmware check.
bool wcdBusUp(GeniI2c *bus, Region &engine) {
    static const uint32_t kGccVote = 0x52008, kVoteBits = (1u << 18) | (1u << 19) | (1u << 20) | (1u << 21) | (1u << 22);
    static const uint32_t kHalts[] = {0x23018, 0x23008, 0x23000, 0x23004, 0x18004, 0x23168, 0x23158, 0x23150, 0x23154, 0x1e4e4};
    static const uint32_t kRcgCmd = 0x18010, kRcgCfg = kRcgCmd + 4, kRcgDfs = kRcgCmd + 0x14, kRcgRateMask = 0x371f, kRcgUpdate = 1;
    static const uint32_t kMclk = (2u << 4) | 1u, kSclFirmware = 0x503018, kSclStock = (7u << 20) | (10u << 10) | 24u;
    if (!mapRegion(engine, 0xa80000, 0x4000)) return false;
    volatile uint32_t *se = engine.va;
    // GPIO 52 (SDA) and 53 (SCL): function 1 (qup0_se0_l0/l1), 2 mA, pull-up.
    for (unsigned i = 0; i < 2; ++i) {
        Region pin = {};
        if (!mapRegion(pin, 0xf100000ull + 0x1000ull * (52 + i), 0x1000)) return false;
        uint32_t cfg = pin.va[0];
        cfg &= ~((15u << 2) | (7u << 6) | (1u << 9) | 3u);
        cfg |= (1u << 2) | 3u;
        pin.va[0] = cfg; barrier();
        pin.map->release();
    }
    {
        AppsSmmuLock guard;
        sm8550_gcc_update32(gGcc.va + kGccVote / 4, 0, kVoteBits);
    }
    for (uint32_t halt : kHalts) {
        volatile uint32_t *reg = gGcc.va + halt / 4;
        if (*reg & (1u << 1)) continue;   // HW_CTL branch: CLK_OFF reads off while idle
        bool ok = false;
        for (unsigned us = 0; us < 200 && !ok; ++us) {ok = !(*reg & (1u << 31)); if (!ok) IODelay(1);}
        if (!ok) {IOLog("[usb] wcd: halt %05x timeout\n", halt); return false;}
    }
    const uint32_t fw = se[GENI_FW_REVISION / 4], interface = se[GENI_IF_DISABLE / 4], status = se[0x40 / 4];
    if (((fw >> 8) & 0xffu) != GENI_PROTO_I2C || (interface & 1u) || (status & 0x1001u)) {
        IOLog("[usb] wcd: SE0 not usable fw=%08x if=%08x status=%08x\n", fw, interface, status);
        return false;
    }
    unsigned clockSelect = 0;
    if (gGcc.va[kRcgDfs / 4] & 1u) {
        while (clockSelect < 8 && (gGcc.va[(kRcgCmd + 0x1c + 4 * clockSelect) / 4] & kRcgRateMask) != 1u) ++clockSelect;
        if (clockSelect == 8) {note("wcd: no dfs level"); return false;}
    } else {
        volatile uint32_t *cfg = gGcc.va + kRcgCfg / 4, *cmd = gGcc.va + kRcgCmd / 4;
        if ((*cfg & kRcgRateMask) != 1u) {
            *cfg = (*cfg & ~kRcgRateMask) | 1u;
            *cmd = *cmd | kRcgUpdate;
            barrier();
        }
        bool done = false;
        for (unsigned us = 0; us < 2000 && !done; ++us) {done = !(*cmd & kRcgUpdate); if (!done) IODelay(1);}
        if (!done || (*cmd & (kRcgUpdate | 1u << 31)) || (*cfg & kRcgRateMask) != 1u) {note("wcd: rcg failed"); return false;}
    }
    se[0x28 / 4] = se[0x28 / 4] | 0x7fu;   // CGC
    se[0xe30 / 4] = se[0xe30 / 4] | 0xfu;  // DMA clock gating
    se[0x24 / 4] = 0x7fu;                  // output control
    se[0x20 / 4] = 1u;                     // force default
    se[0xe18 / 4] = 0;                     // no GSI events
    se[0x7c / 4] = clockSelect;
    const uint32_t inheritedMclk = se[GENI_CLK_CFG / 4], inheritedScl = se[GENI_SCL_COUNTERS / 4];
    const uint32_t timing = inheritedMclk == kMclk && inheritedScl == kSclFirmware ? kSclFirmware : kSclStock;
    se[GENI_CLK_CFG / 4] = kMclk;
    se[GENI_SCL_COUNTERS / 4] = timing;
    barrier();
    const GeniIo io = {i2cRead, i2cWrite, const_cast<uint32_t *>(engine.va)};
    uint32_t config = 0;
    if (geni_i2c_prepare(bus, &io, 0x0e, &config) != 0) {
        IOLog("[usb] wcd: geni prepare failed config=%08x\n", config);
        return false;
    }
    const uint32_t depth = bus->rx_fifo_words;
    se[GENI_RX_WATERMARK / 4] = depth - 1;
    se[GENI_RX_RFR_WATERMARK / 4] = depth;
    // The engine is polled here: keep the SE's output line to the GIC masked so no unclaimed SPI is asserted.
    se[GENI_SE_IRQ_EN / 4] = se[GENI_SE_IRQ_EN / 4] & ~GENI_SE_M_IRQ_EN;
    se[GENI_M_IRQ_CLEAR / 4] = se[GENI_M_IRQ_STATUS / 4];
    barrier();
    return true;
}
// WCD939x access through the backlight owner's shared SE0 bus. The owner
// handles the GENI clocks, interrupts and work-loop gate; this callback only
// drives the WCD registers on the engine it lends us.
class OwnerWcdRegmap {
    GeniI2c &bus;
    bool finish() {
        for (unsigned step = 0; step < 3; ++step) {
            for (unsigned i = 0; i < 100; ++i) {
                const int status = geni_i2c_poll(&bus);
                if (status != GeniPending) return status == GeniDone;
                IODelay(10);
            }
            if (geni_i2c_timeout(&bus) != GeniPending) return false;
        }
        return false;
    }
    bool write(uint8_t reg, uint8_t value) {return !geni_i2c_start_write(&bus, reg, value) && finish();}
    bool readByte(uint8_t reg) {return !geni_i2c_start_read(&bus, reg) && finish();}
public:
    explicit OwnerWcdRegmap(GeniI2c &engine) : bus(engine) {}
    bool read(uint16_t reg, uint8_t &value) {
        if (!write(0, reg >> 8) || !readByte(static_cast<uint8_t>(reg))) return false;
        value = bus.data;
        return true;
    }
    bool update(uint16_t reg, uint8_t mask, uint8_t value) {
        const auto address = static_cast<uint8_t>(reg);
        return write(0, reg >> 8) && readByte(address) &&
               write(address, (bus.data & ~mask) | value) && readByte(address) &&
               (bus.data & mask) == value;
    }
};

bool programWcdOwner(GeniI2c &bus, void *) {
    OwnerWcdRegmap regs(bus);
    constexpr uint16_t chipId1 = 0x439;
    uint8_t revision = 0;
    if (!regs.read(chipId1, revision)) {
        IOLog("[usb] wcd(owner): CHIP_ID read failed error=%u irq=%08x\n", bus.error, bus.error_status);
        return false;
    }
    native_usb_stats[32] = revision;
    IOLog("[usb] wcd(owner): CHIP_ID1=%02x\n", revision);
    if (revision != 1) return false;
    const struct {uint16_t reg; uint8_t mask, value;} route[] = {
        {0x419, 0x10, 0}, {0x413, 3, 1}, {0x020, 9, 9},
        {0x063, 0x77, 0x77}, {0x01e, 0x0e, 0x0c}, {0x021, 0x0e, 0x0c}, {0x0a1, 0xff, 0xff},
        {0x419, 8, 0}, {0x419, 8, 8}, {0x403, 0xff, 0x80}, {0x419, 7, 5},
        {0x404, 0x3c, 0x14}, {0x415, 0xf8, 0xc0}, {0x403, 0x18, 0x18},
    };
    for (const auto &item : route)
        if (!regs.update(item.reg, item.mask, item.value)) {
            IOLog("[usb] wcd(owner): route reg=%03x failed error=%u irq=%08x\n",
                  item.reg, bus.error, bus.error_status);
            return false;
        }
    native_usb_stats[32] |= 1u << 16;
    note("wcd: owner route written");
    return true;
}

// WCD939x reset (TLMM gpio119) and the Harmonium 2.0 USB route table (uke's routeWcd/programWcd).
bool wcdRoute() {
    Region tlmm = {};
    if (!mapRegion(tlmm, 0xf177000, 0x1000)) {note("wcd: reset gpio map failed"); return false;}
    tlmm.va[4 / 4] = tlmm.va[4 / 4] & ~2u; barrier();
    tlmm.va[0] = (tlmm.va[0] & ~0x3ffu) | (1u << 9) | (7u << 6); barrier();
    IOSleep(20);
    tlmm.va[4 / 4] = tlmm.va[4 / 4] | 2u; barrier();
    IOSleep(20);
    tlmm.map->release();
    note("wcd: reset pulsed");
    IOReturn ownerResult = kIOReturnNotReady;
    for (unsigned attempt = 0; attempt < 100; ++attempt) {
        ownerResult = uke_backlight_with_wcd_bus(programWcdOwner);
        if (ownerResult != kIOReturnBusy && ownerResult != kIOReturnNotReady) break;
        IOSleep(10);
    }
    if (ownerResult == kIOReturnSuccess) {
        note("wcd: routed via backlight owner");
        return true;
    }
    if (ownerResult != kIOReturnNotReady) {
        note("wcd: backlight owner route failed");
        return false;
    }
    note("wcd: no backlight owner, direct route");
    static GeniI2c bus;
    Region engine = {};
    if (!wcdBusUp(&bus, engine)) {note("wcd: bus up failed"); return false;}
    note("wcd: bus up");
    uint8_t revision = 0;
    if (!wcdRead(&bus, engine.va, 0x439, &revision)) {note("wcd: chip id read failed"); return false;}
    native_usb_stats[32] = revision;
    IOLog("[usb] wcd: CHIP_ID1=%02x\n", revision);
    if (revision != 1) {note("wcd: not Harmonium 2.0"); return false;}
    static const struct {uint16_t reg; uint8_t mask, value;} route[] = {
        {0x419, 0x10, 0}, {0x413, 3, 1}, {0x020, 9, 9},
        {0x063, 0x77, 0x77}, {0x01e, 0x0e, 0x0c}, {0x021, 0x0e, 0x0c}, {0x0a1, 0xff, 0xff},
        {0x419, 8, 0}, {0x419, 8, 8}, {0x403, 0xff, 0x80}, {0x419, 7, 5},
        {0x404, 0x3c, 0x14}, {0x415, 0xf8, 0xc0}, {0x403, 0x18, 0x18}};
    for (const auto &item : route) {
        if (!wcdUpdate(&bus, engine.va, item.reg, item.mask, item.value)) {
            IOLog("[usb] wcd: route reg=%03x failed error=%u irq=%08x rx=%02x\n", item.reg, bus.error, bus.error_status, bus.data);
            note("wcd: route failed");
            return false;
        }
    }
    native_usb_stats[32] |= 1u << 16;
    note("wcd: route written");
    return true;
}
// QMP USB3/DP combo PHY at 0x88e8000, USB 3 only (uke's initSuperSpeedPhy(lane, false)).  lane < 0 is the stopped role
// (typec control 0); a connected cable gives lane 0 or 1 (usb0_phy_ps), which selects typec control 2 | lane.
bool qmpCliffsInit(int lane) {
    Region tcsr = {}, tlmm = {}, phy = {};
    constexpr uint32_t enable = 1u, halt = 1u << 31, powerUpComplete = 1u << 16, retainRegisters = 1u << 11;
    constexpr unsigned gdsc = 0x50018, gdscCfg = 0x5001c, globalBcr = 0x50008, phyBcr = 0x50000;
    constexpr unsigned auxCmd = 0x39070, auxCfg = 0x39074, aux = 0x39060, comAux = 0x39064, pipe = 0x39068, pipeMux = 0x3906c;
    constexpr unsigned refGate = 0x108, gpioConfig = 0x3ff;
    constexpr unsigned comMode = 0x0, comReset = 0x4, comPower = 0x8, comSwi = 0xc, comTypec = 0x10, resetOverride = 0x1c;
    constexpr unsigned pcsReset = 0x1c00, pcsStatus = 0x1c14, pcsPower = 0x1c40, pcsStart = 0x1c44;
    constexpr uint32_t startBits = 3u, phyStatus = 1u << 6;
    note("qmp: begin");
    if (!mapRegion(tcsr, 0x1ff1000, 0x1000) || !mapRegion(tlmm, 0xf17a000, 0x1000) || !mapRegion(phy, 0x088e8000, 0x3000)) {
        note("qmp: map failed"); return false;
    }
    volatile uint32_t *gcc = gGcc.va;
    auto rdG = [&](unsigned off) -> uint32_t {return gcc[off / 4];};
    auto wrG = [&](unsigned off, uint32_t v) {gcc[off / 4] = v; barrier();};
    auto updG = [&](unsigned off, uint32_t mask, uint32_t v) {wrG(off, (rdG(off) & ~mask) | v);};
    auto waitG = [&](unsigned off, uint32_t mask, uint32_t value, unsigned count) -> bool {
        for (unsigned i = 0; i < count; ++i) {if ((rdG(off) & mask) == value) return true; IODelay(10);}
        return (rdG(off) & mask) == value;
    };
    volatile uint8_t *base = reinterpret_cast<volatile uint8_t *>(phy.va);
    auto phyR = [&](unsigned o) -> uint32_t {return *reinterpret_cast<volatile uint32_t *>(base + o);};
    auto phyW = [&](unsigned o, uint32_t v) {*reinterpret_cast<volatile uint32_t *>(base + o) = v; barrier();};
    auto phyUpd = [&](unsigned o, uint32_t mask, uint32_t v) {phyW(o, (phyR(o) & ~mask) | v);};
    auto phyWait = [&](unsigned o, uint32_t mask, uint32_t value, unsigned count) -> bool {
        for (unsigned i = 0; i < count; ++i) {if ((phyR(o) & mask) == value) return true; IODelay(10);}
        return (phyR(o) & mask) == value;
    };
    const uint32_t gpioBefore = tlmm.va[0], refBefore = tcsr.va[refGate / 4];
    const uint32_t gdscBefore = rdG(gdsc), cfgBefore = rdG(auxCfg), auxBefore = rdG(aux), comBefore = rdG(comAux);
    const uint32_t pipeBefore = rdG(pipe), muxBefore = rdG(pipeMux);
    bool phyAccessible = false;
    const char *phase = "gdsc";
    auto start = [&]() -> bool {
        updG(gdsc, enable, 0);
        IODelay(1);
        if (!waitG(gdscCfg, powerUpComplete, powerUpComplete, 10000)) return false;
        updG(gdsc, retainRegisters, retainRegisters);
        native_usb_stats[6] = rdG(gdsc);
        phase = "aux";
        tcsr.va[refGate / 4] = tcsr.va[refGate / 4] | enable; barrier();
        IODelay(10);
        tlmm.va[0] = (tlmm.va[0] & ~gpioConfig) | (1u | (1u << 2));   // pull down, 2 mA, usb0_phy_ps input
        barrier();
        updG(auxCfg, 0x71f, 1u);   // 19.2 MHz TCXO, /1
        updG(auxCmd, 0, enable);
        if (!(tcsr.va[refGate / 4] & enable) || (tlmm.va[0] & gpioConfig) != 5u || !waitG(auxCmd, enable, 0, 200)) return false;
        updG(aux, enable, enable);
        updG(comAux, enable, enable);
        if (!waitG(aux, halt | enable, enable, 200) || !waitG(comAux, halt | enable, enable, 200)) return false;
        phase = "reset";
        updG(pipe, enable, 0);
        updG(pipeMux, 3u, 0);   // PHY supplies the PIPE clock
        updG(globalBcr, enable, enable);
        updG(phyBcr, enable, enable);
        const bool asserted = waitG(globalBcr, enable, enable, 200) && waitG(phyBcr, enable, enable, 200);
        IODelay(20);
        updG(phyBcr, enable, 0);
        updG(globalBcr, enable, 0);
        if (!asserted || !waitG(globalBcr, enable, 0, 200) || !waitG(phyBcr, enable, 0, 200)) return false;
        phyAccessible = true;
        phyW(comPower, 1);
        phyW(comReset, 1);
        phyW(comReset, 0);
        phyW(resetOverride, 0xf);
        const uint32_t orientation = lane < 0 ? 0u : 2u | ((uint32_t)lane & 1u);
        phyW(comTypec, orientation);
        const uint32_t mode = 1u;         // USB3_MODE
        phyW(comMode, mode);
        phyW(resetOverride, 0);
        phyUpd(comSwi, 3u, 0);
        if ((phyR(comTypec) & 3u) != orientation || (phyR(comMode) & 3u) != mode) return false;
        phyW(pcsPower, 1);
        for (const auto &entry : kMuyuQmpUsb3Init) phyW(entry.offset, entry.value);
        phase = "pipe";
        updG(pipe, enable, enable);
        IODelay(10);
        if (!(rdG(pipe) & enable) || (rdG(pipeMux) & 3u) != 0) return false;
        phase = "pcs";
        phyW(pcsReset, 0);
        phyW(pcsStart, startBits);
        return phyWait(pcsStatus, phyStatus, 0, 1000) &&
               (phyR(pcsReset) & enable) == 0 &&
               (phyR(pcsStart) & startBits) == startBits &&
               (phyR(pcsPower) & enable) != 0;
    };
    const bool ok = start();
    native_usb_stats[33] = phyAccessible ? phyR(pcsStatus) : ~0u;
    IOLog("[usb] qmp: ready=%u phase=%s lane=%d gdsc=%08x/%08x pcs=%08x pipe=%08x mux=%08x\n", ok, phase, lane,
          rdG(gdsc), rdG(gdscCfg), native_usb_stats[33], rdG(pipe), rdG(pipeMux));
    if (phyAccessible) {
        IOLog("[usb] qmp: COM mode=%08x typec=%08x status=%08x; PCS reset=%08x start=%08x power=%08x\n",
              phyR(comMode), phyR(comTypec), phyR(0x24), phyR(pcsReset), phyR(pcsStart), phyR(pcsPower));
    }
    if (ok) { note("qmp: ready"); return true; }
    if (phyAccessible) {phyW(pcsStart, 0); phyW(pcsReset, 1); phyW(pcsPower, 0); phyW(comPower, 0);}
    updG(pipe, enable, 0);
    updG(pipeMux, 3u, muxBefore & 3u);
    updG(pipe, enable, pipeBefore & enable);
    updG(aux, enable, auxBefore & enable);
    updG(comAux, enable, comBefore & enable);
    updG(auxCfg, 0x71f, cfgBefore & 0x71f);
    updG(auxCmd, 0, enable);
    waitG(auxCmd, enable, 0, 200);
    tlmm.va[0] = (tlmm.va[0] & ~gpioConfig) | (gpioBefore & gpioConfig);
    tcsr.va[refGate / 4] = (tcsr.va[refGate / 4] & ~enable) | (refBefore & enable);
    updG(gdsc, enable | retainRegisters, gdscBefore & (enable | retainRegisters));
    note("qmp: failed");
    return false;
}
// The USB 3 path, or false for USB 2 only with the UTMI clock in place of the PIPE clock.
bool superSpeedInit(int lane) {
    Region tlmm = {};
    if (!mapRegion(tlmm, 0xf17a000, 0x1000)) {note("ss: tlmm map failed"); return false;}
    const uint32_t gpio = tlmm.va[4 / 4] & 1u;   // io bit 0: input level of usb0_phy_ps (port select)
    native_usb_stats[34] = gpio;
    tlmm.map->release();
    IOLog("[usb] ss: usb0_phy_ps gpio122=%u lane=%d\n", gpio, lane);
    note("ss: wcd route begin");
    const bool w = wcdRoute();
    note(w ? "ss: wcd route ok" : "ss: wcd route failed");
    if (!w) return false;
    note("ss: qmp begin");
    const bool q = qmpCliffsInit(lane);
    note(q ? "ss: qmp ok" : "ss: qmp failed");
    return q;
}
// uke's uke_usb3_set_orientation(lane): re-program only the QMP COM/PCS for the plugged lane; the WCD939x route stays.
int gProgrammedLane = -1;
bool qmpReprogram(int lane) {
    note("ss: qmp reprogram begin");
    const bool q = qmpCliffsInit(lane);
    note(q ? "ss: qmp reprogram ok" : "ss: qmp reprogram failed");
    if (q) gProgrammedLane = lane;
    return q;
}
Region gSmmu;
// Apple's controller driver does no cache maintenance: Apple's fabric is coherent. Here coherence comes from the SMMU's output
// attributes, as in Linux (dma-coherent, IOMMU_CACHE page tables): a stage 1 context with an identity map of DRAM in 1 GiB blocks,
// Normal write-back inner shareable. The bypass bank keeps device attributes and leaves this master non-coherent. No IOMapper:
// IODMACommand hands the physical address to the core, which the identity map turns back into the same address.
IOBufferMemoryDescriptor *gSmmuTable;
unsigned gSmmuBank, gSmmuPages;
constexpr uint32_t kCbSctlr = 0x0, kCbTcr2 = 0x10, kCbTtbr0 = 0x20, kCbTtbr1 = 0x28, kCbTcr = 0x30, kCbMair0 = 0x38, kCbMair1 = 0x3c, kCbFsr = 0x58,
    kCbTlbiAsid = 0x610, kCbTlbSync = 0x7f0, kCbTlbStatus = 0x7f4;
bool smmuIdentity() {
    if (!mapRegion(gSmmu, kSmmu, 0xd0000)) return false;
    AppsSmmuLock guard;
    if (!guard.ready()) return false;
    const uint32_t idr0 = gSmmu.va[0x20 / 4], idr1 = gSmmu.va[0x24 / 4];
    unsigned groups = idr0 & 255;
    if (groups > 128) groups = 128;
    const unsigned banks = idr1 & 255, pages = 1u << (((idr1 >> 28) & 7) + 1);
    if ((idr1 >> 31) || !groups || banks < 2 || banks > 128 || pages > 128 || (pages + banks) * 4096u > 0xd0000u) return false;
    uint64_t used[2] = {};
    unsigned slot = 0xffffffffu, takeover = 0;
    for (unsigned i = 0; i < groups; ++i) {
        const uint32_t smr = gSmmu.va[(0x800 + 4 * i) / 4];
        if (!(smr & 0x80000000u)) {if (slot == 0xffffffffu) slot = i; continue;}
        const uint32_t s2cr = gSmmu.va[(0xc00 + 4 * i) / 4];
        if (((smr ^ kSid) & 0xffff & ~((smr >> 16) & 0x7fff)) == 0) {
            /* The bootloader leaves the USB stream (SID 0x40) mapped; take that slot over, the way NativeUfs takes
               its own firmware slot, instead of refusing the bring-up. */
            IOLog("[usb] smmu stream %x already mapped at slot %u smr=%08x s2cr=%x: takeover\n", kSid, i, smr, s2cr);
            takeover = 1; slot = i; continue;
        }
        if (((s2cr >> 16) & 3) == 0) used[(s2cr & 127) / 64] |= 1ull << ((s2cr & 127) % 64);
    }
    if (slot == 0xffffffffu) return false;
    (void)takeover;
    // The last bank is the shared bypass bank. Take the highest bank no stream uses and no firmware left enabled.
    unsigned bank = 0xffffffffu;
    for (unsigned b = banks - 1; b-- > 0;) {
        if ((used[b / 64] >> (b % 64)) & 1) continue;
        if (gSmmu.va[(pages + b) * 1024] & 1u) continue;
        bank = b;
        break;
    }
    if (bank == 0xffffffffu) return false;
    gSmmuTable = IOBufferMemoryDescriptor::withOptions((IOOptionBits)kIODirectionInOut | (IOOptionBits)kIOMemoryPhysicallyContiguous, 4096, 4096);
    if (!gSmmuTable || gSmmuTable->prepare() != kIOReturnSuccess) return false;
    uint64_t *table = static_cast<uint64_t *>(gSmmuTable->getBytesNoCopy());
    bzero(table, 4096);
    // T0SZ 28: 64 GiB, the walk starts at level 1. Blocks: AF, inner shareable, AP unprivileged read/write, attribute 0. Below 2 GiB
    // there is no DRAM, and a stray access should fault.
    for (uint64_t i = 2; i < 64; ++i) table[i] = i << 30 | 1ull << 10 | 3ull << 8 | 1ull << 6 | 1ull;
    for (uintptr_t at = reinterpret_cast<uintptr_t>(table); at < reinterpret_cast<uintptr_t>(table) + 4096; at += 64) __asm__ volatile("dc cvac, %0" :: "r"(at) : "memory");
    barrier();
    const uint64_t tablePa = gSmmuTable->getPhysicalSegment(0, nullptr, 0);
    volatile uint32_t *cb = gSmmu.va + (pages + bank) * 1024;
    gSmmu.va[(0x1800 + 4 * bank) / 4] = 1;                                      // CBA2R: AArch64
    gSmmu.va[(0x1000 + 4 * bank) / 4] = 1u << 16 | 0xfu << 12 | 3u << 8;        // CBAR: stage 1 with stage 2 bypass
    cb[kCbTcr2 / 4] = 2u | 7u << 15;                                            // 40-bit output, upstream sign extension
    cb[kCbTcr / 4] = 28u | 1u << 8 | 1u << 10 | 3u << 12 | 1u << 23;            // walks cacheable inner shareable, 4 KiB, no TTBR1
    cb[kCbTtbr0 / 4] = (uint32_t)tablePa; cb[kCbTtbr0 / 4 + 1] = (uint32_t)(tablePa >> 32);
    cb[kCbTtbr1 / 4] = 0; cb[kCbTtbr1 / 4 + 1] = 0;
    cb[kCbMair0 / 4] = 0xff; cb[kCbMair1 / 4] = 0;                              // attribute 0: Normal write-back
    barrier();
    cb[kCbTlbiAsid / 4] = 0;
    cb[kCbTlbSync / 4] = 0;
    barrier();
    for (unsigned i = 0; i < 1000 && (cb[kCbTlbStatus / 4] & 1u); ++i) IODelay(10);
    cb[kCbFsr / 4] = cb[kCbFsr / 4];
    cb[kCbSctlr / 4] = 1u | 1u << 1 | 1u << 2 | 1u << 5 | 1u << 12;             // M, TRE, AFE, CFRE, ASIDPNE
    barrier();
    gSmmu.va[(0xc00 + 4 * slot) / 4] = bank;                                    // S2CR translate to the bank, then the match
    barrier();
    gSmmu.va[(0x800 + 4 * slot) / 4] = 0x80000000u | kSid;
    barrier();
    native_usb_stats[7] = slot | bank << 16;
    gSmmuBank = bank; gSmmuPages = pages;
    const bool ok = (cb[kCbSctlr / 4] & 1u) && (gSmmu.va[(0xc00 + 4 * slot) / 4] & 255) == bank &&
                    gSmmu.va[(0x800 + 4 * slot) / 4] == (0x80000000u | kSid);
    if (!ok) IOLog("qcom-dwc3: SMMU context readback %x %x %x\n", cb[kCbSctlr / 4], gSmmu.va[(0xc00 + 4 * slot) / 4], gSmmu.va[(0x800 + 4 * slot) / 4]);
    return ok;
}
}  // namespace

// A controller's provider: a register window and the core interrupt, in the IOService terms IOFilterInterruptEventSource uses. Device and
// host have a nub each and share the one line: it goes to the nub of the role the core is in.
class QcomDwc3Nub;
static QcomDwc3Nub *volatile gActiveNub;
static bool gLineAttached;
class QcomDwc3Nub : public IOService {
    OSDeclareDefaultStructors(QcomDwc3Nub)
    IOInterruptAction action = nullptr;
    OSObject *target = nullptr;
    void *refcon = nullptr;
    bool enabled = false;
    static void primary(void *) {
        QcomDwc3Nub *self = gActiveNub;
        native_usb_stats[11] = native_usb_stats[11] + 1;
        if (self && self->action) self->action(self->target, self->refcon, self, 0);
    }
    void unmask() {if (gActiveNub == this) armcpu_spi_mask(kIrq, !enabled);}
public:
    static void route(QcomDwc3Nub *nub) {
        armcpu_spi_mask(kIrq, true);
        gActiveNub = nub;
        __asm__ volatile("dmb ish" ::: "memory");
        if (nub) nub->unmask();
    }
    IOReturn getInterruptType(int source, int *type) override {
        if (source != 0 || !type) return kIOReturnNoInterrupt;
        *type = kIOInterruptTypeLevel;
        return kIOReturnSuccess;
    }
    IOReturn registerInterrupt(int source, OSObject *owner, IOInterruptAction handler, void *context) override {
        if (source != 0 || !handler) return kIOReturnNoInterrupt;
        if (action) return kIOReturnNoResources;
        target = owner; refcon = context; action = handler; enabled = false;
        __asm__ volatile("dmb ish" ::: "memory");
        if (!gLineAttached) {
            if (armcpu_spi_attach(kIrq, false, primary, nullptr, nullptr, nullptr) != kIOReturnSuccess) {action = nullptr; return kIOReturnNoResources;}
            gLineAttached = true;
        }
        unmask();
        return kIOReturnSuccess;
    }
    IOReturn unregisterInterrupt(int source) override {
        if (source != 0) return kIOReturnNoInterrupt;
        enabled = false;
        unmask();
        action = nullptr; target = nullptr; refcon = nullptr;
        return kIOReturnSuccess;
    }
    IOReturn enableInterrupt(int source) override {
        if (source != 0) return kIOReturnNoInterrupt;
        enabled = true;
        unmask();
        return kIOReturnSuccess;
    }
    IOReturn disableInterrupt(int source) override {
        if (source != 0) return kIOReturnNoInterrupt;
        enabled = false;
        unmask();
        return kIOReturnSuccess;
    }
};
OSDefineMetaClassAndStructors(QcomDwc3Nub, IOService)

// Whether the device stack may have the core: false while the core is in the host role or going there.
static volatile bool gDeviceStackAllowed = true;
class QcomDwc3Xdci : public AppleUSBXDCI {
    OSDeclareDefaultStructors(QcomDwc3Xdci)
    uint32_t read(uint32_t offset) {return (*reinterpret_cast<volatile uint32_t **>(reinterpret_cast<uint8_t *>(this) + 0x450))[offset / 4];}
    void write(uint32_t offset, uint32_t value) {(*reinterpret_cast<volatile uint32_t **>(reinterpret_cast<uint8_t *>(this) + 0x450))[offset / 4] = value; barrier();}
public:
    bool start(IOService *provider) override {
        uint8_t *self = reinterpret_cast<uint8_t *>(this);
        IOMemoryMap *map = provider->mapDeviceMemoryWithIndex(0, kIOMapInhibitCache);
        if (!map) return false;
        *reinterpret_cast<IOMemoryMap **>(self + 0x448) = map;
        *reinterpret_cast<uint64_t *>(self + 0x450) = map->getVirtualAddress();
        return AppleUSBXDCI::start(provider);
    }
    // True keeps the family's already selected configuration list (IOUSBDeviceController builds it when this is false): Apple's SoC
    // classes answer from their IOPort transport object, and this class has none. The USB 3 descriptors follow the speed instead.
    bool XDCI_KEEP_CONFIGURATIONS() override {return false;}
    bool XDCI_TRANSPORT_ACTIVE() override {return true;}
    // The power the family asks for at each change, including when configd's description starts the stack: off while the host role has the core.
    uint32_t XDCI_DESIRED_POWER() override {return gDeviceStackAllowed ? AppleUSBXDCI::XDCI_DESIRED_POWER() : 0;}
    IOReturn XDCI_POWER_ON() override {
        native_usb_stats[12] = native_usb_stats[12] + 1;
        vbusOverride(true);
        native_usb_stats[15] = read(0x70c);
        return kIOReturnSuccess;
    }
    IOReturn XDCI_POWER_OFF() override {
        native_usb_stats[13] = native_usb_stats[13] + 1;
        vbusOverride(false);
        return kIOReturnSuccess;
    }
    // One event buffer and interrupter; the Linux driver has one as well. The scale and the periodic count are read in the reset.
    void XDCI_PARAMETERS() override {
        uint32_t *fields = reinterpret_cast<uint32_t *>(reinterpret_cast<uint8_t *>(this) + 0x2628);
        fields[0] = 1; fields[1] = 0; fields[2] = 4; fields[3] = 4;
    }
    IOReturn XDCI_CONTROLLER_RESET() override {
        const IOReturn result = AppleUSBXDCI::XDCI_CONTROLLER_RESET();
        native_usb_stats[14] = (uint32_t)result;
        if (result != kIOReturnSuccess) return result;
        uint32_t *fields = reinterpret_cast<uint32_t *>(reinterpret_cast<uint8_t *>(this) + 0x2628);
        // dwc3_core_setup_global_control keeps the power down scale the hardware resets to when there is no suspend clock.
        const uint32_t gctl = read(0x110);
        fields[1] = gctl >> 19;
        write(0x110, (gctl & ~(3u << 12)) | 2u << 12);
        // dwc3_gadget_setup_nump: RAM2 bytes less 24 for the event overhead and 16 per setup, in 1 KiB packets, at most 16.
        const uint32_t hw0 = read(0x140), hw6 = read(0x158), hw7 = read(0x15c);
        const uint32_t mdwidth = ((hw0 >> 8) & 0xffu) | ((hw6 >> 8) & 3u) << 8;
        const uint32_t ram2 = hw7 >> 16;
        uint32_t nump = ram2 * mdwidth / 8 > 40 ? (ram2 * mdwidth / 8 - 40) / 1024 : 1;
        fields[2] = nump > 16 ? 16 : nump ? nump : 1;
        native_usb_stats[2] = hw0; native_usb_stats[3] = read(0x14c); native_usb_stats[4] = hw7;
        // snps,dis_u2_susphy_quirk, snps,dis_enblslpm_quirk: this board never suspends the eUSB2 PHY clock from the core.
        write(0x200, read(0x200) & ~(1u << 6 | 1u << 8));
        write(0x2c0, read(0x2c0) & ~(1u << 17));
        // As uke's setCoreRole: the PHY clock selection is re-applied after the controller reset.
        restorePipeClock();
        // DCFG.DEVSPD (bits 2:0): 4 = SuperSpeed Gen 1 when the SS PHY runs, 0 = High Speed.  The stock XDCI reset leaves
        // DEVSPD = 0, so the core stayed High Speed even with the QMP running (gm96-99); uke writes the speed here too.
        // snps,usb2-gadget-lpm-disable: DCFG.LPMCap (bit 22) stays clear.
        const uint32_t speed = gSuperSpeed ? 4u : 0u;
        write(0x700, (read(0x700) & ~(7u | (1u << 22))) | speed);
        native_usb_stats[16] = read(0x700); native_usb_stats[17] = read(0x110); native_usb_stats[18] = read(0x200);
        return result;
    }
    // Bandwidth accounting of Apple's fabric: nothing to vote for on this SoC, the SN2 vote covers the peak.
    // The family's power states: 4 starts the bus (the cable-connected path of Apple's SoC classes), 0 takes it off.
    IOReturn cable(bool connected) {return changePowerStateTo(connected ? 4 : 0);}
    uint32_t XDCI_PERIODIC_USAGE() override {return *reinterpret_cast<uint32_t *>(reinterpret_cast<uint8_t *>(this) + 0x58c) != 0;}
    void XDCI_PERIODIC_SET(uint32_t) override {}
};
OSDefineMetaClassAndStructors(QcomDwc3Xdci, AppleUSBXDCI)

// Host mode: Apple's xHCI driver as it is on a PCI controller, with what Linux's dwc3 host glue requires of the core.
class QcomDwc3Xhci : public AppleUSBXHCI {
    OSDeclareDefaultStructors(QcomDwc3Xhci)
public:
    // Once the ports exist the family leaves the controller's power to them, and an idle port lets it fall to off: a halted controller reports
    // no attach, and what wakes it on Apple's hardware is the Type-C transport's cable report, which this class does not have. The role follows
    // the port manager, so this controller exists only with a peripheral on the cable: kPowerStateOn for as long as it exists.
    uint32_t XHCI_DESIRED_POWER() override {return 3;}
    // write-64-hi-lo-quirk: a 64-bit register is two 32-bit accesses, the high half written first.
    uint64_t XHCI_READ64(void *base, uint32_t offset) override {
        volatile uint32_t *at = reinterpret_cast<volatile uint32_t *>(static_cast<uint8_t *>(base) + offset);
        const uint64_t low = at[0];
        return low | (uint64_t)at[1] << 32;
    }
    void XHCI_WRITE64(void *base, uint32_t offset, uint64_t value) override {
        volatile uint32_t *at = reinterpret_cast<volatile uint32_t *>(static_cast<uint8_t *>(base) + offset);
        at[1] = (uint32_t)(value >> 32);
        barrier();
        at[0] = (uint32_t)value;
        barrier();
    }
};
OSDefineMetaClassAndStructors(QcomDwc3Xhci, AppleUSBXHCI)

namespace {
bool bringUp() {
    stage(1);
    {
        int forced = -1;
        if (PE_parse_boot_argn("usb-ss-lane", &forced, sizeof forced) && forced >= 0 && forced <= 1) {
            gLaneOverride = forced;
            IOLog("[usb] ss: lane forced to %d\n", forced);
        }
    }
    if (!mapRegion(gGcc, kGcc, 0x1f0000) || !mapRegion(gTcsrMap, kTcsr, 0x1000) || !mapRegion(gPhy, kPhy, 0x1000) ||
        !mapRegion(gScratch, kQscratch & ~0xfffull, 0x1000)) {stage(-1); return false;}
    gScratch.va += (kQscratch & 0xfff) / 4;
    stage(2);
    if (!powerRails()) {stage(-2); return false;}
    stage(3);
    note("gdsc: usb3 phy gdsc 0x50018 on");
    if (!gdsc(0x50018, 6)) {stage(-3); return false;}
    note("gdsc: usb3 phy gdsc done");
    note("gdsc: usb30 prim gdsc 0x39004 on");
    if (!gdsc(0x39004, 5)) {stage(-3); return false;}
    note("gdsc: usb30 prim gdsc done");
    stage(4);
    if (!clocksAndResets()) {stage(-4); return false;}
    stage(5);
    if (!smmuIdentity()) {stage(-5); return false;}
    stage(6);
    if (!repeater(true, false)) {stage(-6); return false;}
    stage(7);
    note("phy: eusb2 init begin");
    phyInit();
    note("phy: eusb2 init done");
    IOSleep(2);
    note("ss: superSpeedInit begin");
    gSuperSpeed = superSpeedInit(-1);
    note(gSuperSpeed ? "ss: superSpeed ok" : "ss: superSpeed failed (usb2 only)");
    if (!restorePipeClock()) {stage(-8); return false;}
    note(gSuperSpeed ? "ss: pipe clock selected" : "ss: utmi clock selected");
    stage(8);
    Region window = {};
    if (!mapRegion(window, kAppleWindow, 0x1000)) {stage(-8); return false;}
    const uint32_t id = window.va[0x120 / 4];
    native_usb_stats[1] = id;
    window.map->release();
    if ((id & 0xffff0000u) != 0x55330000u && (id & 0xffff0000u) != 0x33310000u && (id & 0xffff0000u) != 0x33320000u) {stage(-9); return false;}
    stage(9);
    return true;
}
}  // namespace
QcomDwc3Xdci *gController;
int gVbusOn = -1, gVbusApplied = -1;
QcomUcsi gUcsi;
// One role at a time, changed on one thread: the system's start and stop paths block, and the battery work loop reports the cable.
enum Role {kRoleNone, kRoleDevice, kRoleHost};
IOLock *gRoleLock;
int gRoleWanted, gRoleApplied, gCoreRole = kRoleDevice;
bool gForceHost;
Region gGlobals, gXhciRegs;
QcomDwc3Nub *gDeviceNub, *gHostNub;
QcomDwc3Xhci *gHost;
void wantRole(int role) {
    if (!gRoleLock) return;
    IOLockLock(gRoleLock);
    gRoleWanted = role;
    IOLockWakeup(gRoleLock, &gRoleWanted, false);
    IOLockUnlock(gRoleLock);
}
// What is known now, by ucsi_partner_change: the port manager when it answered, which tells a USB host from a charger and a peripheral; the
// charger firmware's online value until then, or if UCSI does not come up.
void cableChanged() {
    int role = gVbusOn > 0 ? kRoleDevice : kRoleNone;
    if (gUcsi.status_valid) {
        role = kRoleNone;
        if (gUcsi.connected && gUcsi.usb) {
            if (gUcsi.partner == kUcsiPartnerDfp) role = kRoleDevice;
            else if (gUcsi.partner == kUcsiPartnerUfp || gUcsi.partner == kUcsiPartnerCableUfp) role = kRoleHost;
        }
    }
    wantRole(gForceHost ? kRoleHost : role);
}
void forceHostThread(void *seconds, wait_result_t) {
    IOSleep((uint32_t)reinterpret_cast<uintptr_t>(seconds) * 1000);
    gForceHost = true;
    cableChanged();
    // usb-back=<seconds in the host role>: then what the cable says, for an unattended run of the way back.
    unsigned back = 0;
    if (PE_parse_boot_argn("usb-back", &back, sizeof back) && back) {
        IOSleep(back * 1000);
        gForceHost = false;
        cableChanged();
    }
}
void leaveRole(int role) {
    if (role == kRoleDevice) {
        IOService::getResourceService()->removeProperty("AppleUSBCableType");
        // The family stops the bus through XDCI_POWER_OFF; with no description from configd yet the bus was never on and it does not come.
        const uint32_t before = native_usb_stats[13];
        native_usb_stats[20] = (uint32_t)gController->cable(false);
        for (unsigned i = 0; i < 200 && native_usb_stats[13] == before; ++i) IOSleep(10);
    } else if (role == kRoleHost && gHostNub) {
        // A removed PCI controller's path: the family stops its devices and the controller.
        gHostNub->terminate(kIOServiceSynchronous);
        gHostNub->release();
        gHostNub = nullptr; gHost = nullptr;
        QcomDwc3Nub::route(nullptr);
    }
}
// __dwc3_set_mode: a core soft reset between the roles, then the port capability.
void setCoreRole(int role) {
    if (gCoreRole == role) return;
    volatile uint32_t *gctl = gGlobals.va + 0x110 / 4;
    QcomDwc3Nub::route(nullptr);
    *gctl = *gctl | 1u << 11;
    barrier();
    IOSleep(100);
    *gctl = *gctl & ~(1u << 11);
    barrier();
    *gctl = (*gctl & ~(3u << 12)) | (role == kRoleHost ? 1u : 2u) << 12;
    barrier();
    // snps,dis_u2_susphy_quirk, snps,dis_enblslpm_quirk, as in the device reset.
    gGlobals.va[0x200 / 4] = gGlobals.va[0x200 / 4] & ~(1u << 6 | 1u << 8);
    gGlobals.va[0x2c0 / 4] = gGlobals.va[0x2c0 / 4] & ~(1u << 17);
    barrier();
    gCoreRole = role;
    gDeviceStackAllowed = role == kRoleDevice;
    repeater(false, role == kRoleHost);
}
// qmp_combo_typec_switch_set and ps5169: the lanes follow the plug. The GPIO means something once a cable is in.
void followOrientation() {
    /* The upstream board reads its orientation gpio 11 out of the SM8550 TLMM page 0xf10b000; on Cliffs that page is
       not the pin block.  muyu's pins live at 0x0f100000 + 0x1000 * gpio: the port select usb0_phy_ps is gpio122,
       io bit 0 is its input level.  Reading 0xf10b004 reset the tablet at the end of gm94. */
    if (!gSuperSpeed) return;
    Region tlmm = {};
    if (!mapRegion(tlmm, 0xf17a000, 0x1000)) return;
    const uint32_t reverse = tlmm.va[4 / 4] & 1u;
    tlmm.map->release();
    int lane = (int)(reverse & 1u);
    if (gLaneOverride >= 0) lane = gLaneOverride;
    // uke programs the QMP for the stopped role at bring-up and for the plugged lane (usb0_phy_ps, 0 or 1) once the cable
    // is known; without that re-program COM TYPEC stays 0 and the SS lanes are never connected (gm96: High Speed only).
    if (reverse != native_usb_stats[34] || lane != gProgrammedLane) {
        IOLog("[usb] ss: lane %d -> %d, reprogram QMP\n", gProgrammedLane, lane);
        gSuperSpeed = qmpReprogram(lane);
        restorePipeClock();
    }
}
void enterHost() {
    QcomDwc3Nub *nub = OSTypeAlloc(QcomDwc3Nub);
    // DWC3_XHCI_REGS_END: the host registers below the global ones.
    IODeviceMemory *range = IODeviceMemory::withRange(kCore, 0x8000);
    OSArray *ranges = range ? OSArray::withObjects((const OSObject **)&range, 1) : nullptr;
    OSData *zero = OSData::withBytes("\0\0\0\0", 4);
    bool done = false;
    if (nub && nub->init() && ranges && zero) {
        nub->setDeviceMemory(ranges);
        nub->setName("usb-host0");
        nub->setProperty("bus-number", zero);
        if (nub->attach(IOService::getPlatform())) {
            nub->registerService();
            QcomDwc3Nub::route(nub);
            QcomDwc3Xhci *host = OSTypeAlloc(QcomDwc3Xhci);
            if (host && host->init() && host->attach(nub)) {
                done = host->start(nub);
                if (!done) host->detach(nub);
                else gHost = host;
            }
            OSSafeReleaseNULL(host);
        }
    }
    native_usb_stats[46] = (native_usb_stats[46] & 0xffff0000u) | (done ? 1u : 2u);
    OSSafeReleaseNULL(ranges); OSSafeReleaseNULL(range); OSSafeReleaseNULL(zero);
    if (done) gHostNub = nub;
    else if (nub) {QcomDwc3Nub::route(nullptr); nub->terminate(kIOServiceSynchronous); nub->release();}
}
void enterRole(int role) {
    if (role == kRoleNone) return;
    followOrientation();
    setCoreRole(role);
    if (role == kRoleHost) {
        vbusOverride(false);
        enterHost();
    } else {
        QcomDwc3Nub::route(gDeviceNub);
        // A USB host on the cable: lockdownd's launch event, then the family goes on the bus when configd's description arrives.
        IOService::getResourceService()->setProperty("AppleUSBCableType", "USBHost");
        native_usb_stats[20] = (uint32_t)gController->cable(true);
    }
}
void hostStats() {
    if (gCoreRole != kRoleHost) return;
    const uint32_t cap = gXhciRegs.va[0];
    const volatile uint32_t *op = gXhciRegs.va + (cap & 0xffu) / 4;
    native_usb_stats[47] = op[0]; native_usb_stats[48] = op[1];
    native_usb_stats[49] = op[0x400 / 4]; native_usb_stats[50] = op[0x410 / 4];
    native_usb_stats[51] = gXhciRegs.va[1];
    if (gHost) native_usb_stats[46] = (native_usb_stats[46] & 0xffff00ffu) | (uint32_t)gHost->getPowerState() << 8;
    // What the system's stack enumerated: how many devices now, the last one's vendor and product (kept after it leaves).
    OSDictionary *match = IOService::serviceMatching("IOUSBHostDevice");
    OSIterator *devices = match ? IOService::getMatchingServices(match) : nullptr;
    uint32_t count = 0;
    while (OSObject *object = devices ? devices->getNextObject() : nullptr) {
        ++count;
        IORegistryEntry *entry = OSDynamicCast(IORegistryEntry, object);
        OSNumber *vendor = entry ? OSDynamicCast(OSNumber, entry->getProperty("idVendor")) : nullptr;
        OSNumber *product = entry ? OSDynamicCast(OSNumber, entry->getProperty("idProduct")) : nullptr;
        if (vendor && product) native_usb_stats[53] = vendor->unsigned32BitValue() << 16 | (product->unsigned32BitValue() & 0xffffu);
    }
    native_usb_stats[52] = count;
    OSSafeReleaseNULL(devices); OSSafeReleaseNULL(match);
}
void roleThread(void *, wait_result_t) {
    for (;;) {
        IOLockLock(gRoleLock);
        while (gRoleWanted == gRoleApplied) {
            if (gRoleApplied != kRoleHost) IOLockSleep(gRoleLock, &gRoleWanted, THREAD_UNINT);
            else {
                uint64_t deadline;
                clock_interval_to_deadline(1, kSecondScale, &deadline);
                IOLockSleepDeadline(gRoleLock, &gRoleWanted, deadline, THREAD_UNINT);
                hostStats();
            }
        }
        const int role = gRoleWanted;
        IOLockUnlock(gRoleLock);
        if (role == kRoleHost) gDeviceStackAllowed = false;
        leaveRole(gRoleApplied);
        gRoleApplied = kRoleNone;
        enterRole(role);
        gRoleApplied = role;
        native_usb_stats[44] = (uint32_t)role | (uint32_t)gRoleWanted << 8 | (uint32_t)gCoreRole << 16;
        native_usb_stats[45] = native_usb_stats[45] + 1;
        native_usb_stats[35] = ((native_usb_stats[35] & 0xffffu) + 1) | (uint32_t)(role == kRoleDevice) << 16;
    }
}
extern "C" void qcom_dwc3_vbus(int online) {
    gVbusOn = online != 0;
    cableChanged();
}
extern "C" void qcom_dwc3_host_load(int result) {native_usb_stats[46] = (uint32_t)result << 16;}
// The USB-C owner on the PMIC channel; the board's battery service owns the channel and its work loop, and calls these there.
extern "C" uint32_t qcom_ucsi_start(uint8_t *out) {return ucsi_start(&gUcsi, out);}
static void ucsiStats() {
    native_usb_stats[40] = (uint32_t)gUcsi.state | gUcsi.version << 16;
    native_usb_stats[41] = gUcsi.status;
    native_usb_stats[42] = gUcsi.cci;
    native_usb_stats[43] = gUcsi.changes | gUcsi.errors << 16;
}
extern "C" uint32_t qcom_ucsi_receive(const uint8_t *data, uint32_t length, uint8_t *out) {
    const uint32_t n = ucsi_receive(&gUcsi, data, length, out);
    ucsiStats();
    if (gUcsi.state == kUcsiReady && !n) cableChanged();
    return n;
}
extern "C" uint32_t qcom_ucsi_tick(uint8_t *out) {
    const uint32_t n = ucsi_tick(&gUcsi, out);
    ucsiStats();
    return n;
}
extern "C" bool qcom_ucsi_polling(void) {return gUcsi.polling != 0;}
extern "C" uint32_t qcom_ucsi_request_data_host(uint8_t *out) {
    const uint32_t bytes = ucsi_request_data_host(&gUcsi, out);
    ucsiStats();
    return bytes;
}
extern "C" int qcom_ucsi_data_host(void) {return ucsi_data_host(&gUcsi);}
extern "C" bool qcom_ucsi_connection(uint32_t *generation, uint32_t *status) {
    if (!gUcsi.status_valid || gUcsi.state == kUcsiFailed) return false;
    *generation = gUcsi.connection_generation;
    *status = gUcsi.status;
    return true;
}
// The hardware, before the classes exist: a failure leaves the system running with USB off.
extern "C" bool qcom_dwc3_bring_up(void) {return bringUp();}
// After the module's metaclasses are registered: publish the provider and start the controller.
// For bring-up (usb=2): what the core and the SMMU see while the system stack runs, sampled about every 5 ms for the link state.
// cycle (usb=3) also takes the controller off the bus and back once, the path a cable removal runs, for an unattended host check.
extern "C" void qcom_dwc3_diag(bool cycle) {
    Region window = {};
    if (!mapRegion(window, kAppleWindow, 0x1000) || !gSmmu.va) return;
    const uint32_t pages = gSmmuPages, bank = gSmmuBank;
    uint32_t lastLink = ~0u, lastDsts = ~0u, lastSel = ~0u;
    unsigned rows = 0;
    int probe = 0;
    PE_parse_boot_argn("usb-ss-probe", &probe, sizeof probe);
    for (uint32_t tick = 0;; ++tick) {
        // usb-ss-probe=1: the lane strap is only valid while the CC logic drives it; try the other lane once and re-enter the role.
        if (probe && gSuperSpeed && gProgrammedLane >= 0 && tick == 2400) {
            const int next = 1 - gProgrammedLane;
            gLaneOverride = next;
            IOLog("[usb] ss: probe flip lane %d -> %d\n", gProgrammedLane, next);
            gSuperSpeed = qmpReprogram(next);
            restorePipeClock();
            native_usb_stats[39] = 0x100u | (uint32_t)next;
        }
        if (probe && tick == 4400) {wantRole(kRoleNone); native_usb_stats[39] = 0x201u;}
        if (probe && tick == 6400) {wantRole(kRoleDevice); native_usb_stats[39] = 0x202u;}
        const uint32_t ltssm = window.va[0x164 / 4];
        native_usb_stats[36] = native_usb_stats[36] | 1u << ((ltssm >> 22) & 15u);
        native_usb_stats[37] = ltssm;
        const uint32_t sel = gScratch.va[0x8 / 4] & 0x109u, dsts = window.va[0x70c / 4];
        const uint32_t dcfg = window.va[0x700 / 4], dctl = window.va[0x704 / 4], gctl = window.va[0x110 / 4];
        if ((ltssm != lastLink || (dsts & 0x7c0007u) != (lastDsts & 0x7c0007u) || sel != lastSel) && rows < 48) {
            ++rows; lastLink = ltssm; lastDsts = dsts; lastSel = sel;
            IOLog("[usb] ss: link=%08x ltssm=%x dsts=%08x dcfg=%08x dctl=%08x gctl=%08x sel=%08x pipe=%08x phy2=%08x\n", ltssm,
                  (ltssm >> 22) & 15u, dsts, dcfg, dctl, gctl, sel, window.va[0x2c0 / 4], window.va[0x200 / 4]);
        }
        if (!(tick % 400)) {
            native_usb_stats[22] = window.va[0x100 / 4]; native_usb_stats[23] = window.va[0x104 / 4]; native_usb_stats[24] = window.va[0x11c / 4];
            native_usb_stats[25] = gSmmu.va[0x48 / 4];
            native_usb_stats[26] = window.va[0x70c / 4]; native_usb_stats[27] = window.va[0x720 / 4]; native_usb_stats[28] = window.va[0x40c / 4];
            native_usb_stats[29] = window.va[0x80c / 4]; native_usb_stats[30] = gSmmu.va[(pages + bank) * 1024 + 0x58 / 4]; native_usb_stats[31] = window.va[0x408 / 4];
            native_usb_stats[38] = window.va[0x2c0 / 4];
        }
        if (cycle && tick == 16000) {wantRole(kRoleNone); native_usb_stats[39] = 1;}
        if (cycle && tick == 18000) {wantRole(kRoleDevice); native_usb_stats[39] = 2;}
        IOSleep(5);
    }
}
extern "C" void qcom_dwc3_publish(void) {
    do {
        OSData *zero = OSData::withBytes("\0\0\0\0", 1);
        QcomDwc3Nub *nub = OSTypeAlloc(QcomDwc3Nub);
        IOService *platform = IOService::getPlatform();
        IODeviceMemory *range = IODeviceMemory::withRange(kAppleWindow, 0x1000);
        OSArray *ranges = range ? OSArray::withObjects((const OSObject **)&range, 1) : nullptr;
        if (!nub || !nub->init() || !ranges || !zero) {stage(-12); break;}
        nub->setDeviceMemory(ranges);
        nub->setName("usb-drd0");
        nub->setProperty("bus-number", zero);
        nub->setProperty("configuration-string", (void *)"standardMuxOnly", 16);
        // snps,dis-u1-entry-quirk, snps,dis-u2-entry-quirk.
        nub->setProperty("u1-init-disable", true);
        nub->setProperty("u2-init-disable", true);
        if (!nub->attach(platform)) {stage(-13); break;}
        nub->registerService();
        OSSafeReleaseNULL(ranges); OSSafeReleaseNULL(range); OSSafeReleaseNULL(zero);
        stage(10);
        QcomDwc3Xdci *controller = OSTypeAlloc(QcomDwc3Xdci);
        if (!controller || !controller->init()) {stage(-14); break;}
        if (!controller->attach(nub)) {stage(-15); break;}
        const bool started = controller->start(nub);
        native_usb_stats[19] = started;
        if (!started) {stage(-16); break;}
        stage(11);
        gController = controller;
        gDeviceNub = nub;
        gActiveNub = nub;
        // The core stays in the device role until a role asks otherwise: the controller's reset set it.
        thread_t thread = nullptr;
        // usb-host=<seconds>: the host role that long after this point, whatever is on the cable, to bring the controller up with nothing
        // plugged in and to run the change of role.
        unsigned forced = 0;
        PE_parse_boot_argn("usb-host", &forced, sizeof forced);
        gRoleLock = IOLockAlloc();
        if (!gRoleLock || !mapRegion(gGlobals, kAppleWindow, 0x1000) || !mapRegion(gXhciRegs, kCore, 0x1000) ||
            kernel_thread_start(roleThread, nullptr, &thread) != KERN_SUCCESS) {stage(-17); break;}
        thread_deallocate(thread);
        if (forced && kernel_thread_start(forceHostThread, reinterpret_cast<void *>((uintptr_t)forced), &thread) == KERN_SUCCESS) thread_deallocate(thread);
        __atomic_thread_fence(__ATOMIC_RELEASE);
        // The cable as the charger firmware reports it; it may have answered before the controller existed. With neither yet, the device
        // role: a host needs no action from this end to be seen.
        if (gVbusOn < 0 && !gUcsi.status_valid) gVbusOn = 1;
        cableChanged();
        stage(12);
    } while (false);
}
