#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
# Adapted from UniXNU-sheng 1dea4c6533b7d178e31292dac2dd1970ceebf487.
"""Bind the owned GOP backend to the original IOMobileFramebufferLegacy of the iPadOS 27 (24A446) fileset.

The class ABI (vtable targets and diversities, instance size, field offsets, original bindings) comes from the reviewed fixture
legacy-display-24A446.json. The kernel is arm64e: every vtable entry of the owned subclass must carry the diversity the original
callers authenticate with, so every original slot is declared under a name whose discriminator is that slot's diversity. Original
code is bound at its fileset address plus the collection slide; no original instruction or vtable is changed.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tomllib
from kernel_target import ARCH, IOS_VERSION, TRIPLE, check_object
from muyu_gop_touch_trace import (GOP_REVISION, GOP_SOURCE, STAGED_SOURCE, STAGING_HELPER,
                                  TOUCH_REQUEST_TRACE, stage_gop_source)
BUILD = '24A446'
if (ARCH, IOS_VERSION, os.environ.get('UNIXNU_IPSW_BUILD'), os.environ.get('UNIXNU_XNU_TARGET')) != (
        'arm64e', '27.0', BUILD, 'ios'):
    raise SystemExit('Muyu Legacy display requires arm64e iPadOS 27.0.1 (24A446)')
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'build/native-legacy-display'
OUT.mkdir(parents=True, exist_ok=True)
ABI_PATH = ROOT / 'scripts/data/ipados-27.0.1-24A446/legacy-display.json'
abi = json.loads(ABI_PATH.read_text())
# IOService vtable length in this arm64e kernel.
BASE = 168
slide = int(abi['collection_slide'], 16)
# Original targets are fixed collection addresses. XnuPrelink recomputes the
# BTI/B adapter displacement after placing native text; no prior build is needed.
slots = [(int(t, 16), int(d, 16)) for t, d in abi['slots']]
D, R = abi['display'], abi['request']


def run(cmd, **kw):
    return subprocess.check_output([str(x) for x in cmd], timeout=300, **kw)


def require(v, why):
    if not v:
        raise SystemExit(why)


def sha(p):
    with Path(p).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


gop_root = (ROOT / GOP_SOURCE).parent.resolve()
require(Path(run(['git', '-C', gop_root, 'rev-parse', '--show-toplevel'], text=True).strip()).resolve() == gop_root
        and run(['git', '-C', gop_root, 'rev-parse', 'HEAD'], text=True).strip() == GOP_REVISION,
        f'Use the pinned 24A446 GopFramebuffer checkout {GOP_REVISION} with --local-module')
try:
    staged_source, gop_source_hash, staged_gop_hash = stage_gop_source(ROOT / GOP_SOURCE, ROOT)
except (OSError, ValueError) as error:
    raise SystemExit(f'Cannot stage the exact reviewed Muyu GOP source: {error}')
require(staged_source == ROOT / STAGED_SOURCE, 'Expected deterministic 24A446 GOP staging path')


def discriminator(name):
    """clang ptrauth_string_discriminator: SipHash-2-4 with the fixed key, modulo 0xffff, plus one."""
    mask = (1 << 64) - 1
    rotl = lambda x, b: ((x << b) | (x >> (64 - b))) & mask  # noqa: E731
    key = bytes([0xb5, 0xd4, 0xc9, 0xeb, 0x79, 0x10, 0x4a, 0x79, 0x6f, 0xec, 0x8b, 0x1b, 0x42, 0x87, 0x81, 0xd4])
    k0, k1 = struct.unpack('<2Q', key)
    v = [0x736f6d6570736575 ^ k0, 0x646f72616e646f6d ^ k1, 0x6c7967656e657261 ^ k0, 0x7465646279746573 ^ k1]

    def rounds(n):
        for _ in range(n):
            v[0] = (v[0] + v[1]) & mask; v[1] = rotl(v[1], 13) ^ v[0]; v[0] = rotl(v[0], 32)
            v[2] = (v[2] + v[3]) & mask; v[3] = rotl(v[3], 16) ^ v[2]
            v[0] = (v[0] + v[3]) & mask; v[3] = rotl(v[3], 21) ^ v[0]
            v[2] = (v[2] + v[1]) & mask; v[1] = rotl(v[1], 17) ^ v[2]; v[2] = rotl(v[2], 32)
    data = name.encode()
    full = len(data) & ~7
    for i in range(0, full, 8):
        m = struct.unpack_from('<Q', data, i)[0]
        v[3] ^= m; rounds(2); v[0] ^= m
    b = len(data) << 56 & mask
    for i, c in enumerate(data[full:]):
        b |= c << (8 * i)
    v[3] ^= b; rounds(2); v[0] ^= b; v[2] ^= 0xff; rounds(4)
    return (v[0] ^ v[1] ^ v[2] ^ v[3]) % 0xffff + 1


# Prototypes of the original slots the owned backend overrides or calls; every other slot is an opaque dispatch target.
PROTOTYPES = {
    'isMainDisplay': 'bool isMainDisplay()', 'getDotPitch': 'IOReturn getDotPitch(uint32_t *)',
    'getFramebufferID': 'uint32_t getFramebufferID()',
    'setDisplayMode': 'IOReturn setDisplayMode(uint32_t,uint32_t)',
    'readExternalMode': 'IOReturn readExternalMode(void *,uint32_t,uint32_t,const uint64_t *,uint32_t,void *,uint32_t)',
    'supportedFrameInfo': 'IOReturn supportedFrameInfo(uint32_t,uint32_t *,char *,uint32_t *)=0',
    'getDisplayDimensions': 'void getDisplayDimensions(uint32_t *,uint32_t *)', 'startHardware': 'bool startHardware()',
    'completionClock': 'uint64_t completionClock()',
    'kickSwapQueue': 'void kickSwapQueue()', 'completeCurrentSwap': 'void completeCurrentSwap()',
    'validateSwap': 'bool validateSwap(const OriginalLegacySwapRequest *)',
    'getRefreshAttributes': 'bool getRefreshAttributes(uint64_t *,bool)',
    'collectCompletionReports': 'IOReturn collectCompletionReports(uint32_t,void *,uint32_t *,uint32_t)=0',
    'applyStateRequest': 'int applyStateRequest(OriginalLegacyStateRequest *,bool)',
    # Slot 366: swap_wait_gated calls it (this only, result logged) after a swap waited 5 s, then cancels its own queue (slot 367).
    'cancelSwapsAfterTimeout': 'bool cancelSwapsAfterTimeout()',
    # Slot 316 initializes optional family state and returns void; x0 is not an IOSurface result.
    'create_default_fb_surface': 'void create_default_fb_surface()'}
by_slot = {slot: name for name, slot in abi['methods'].items()}
PURE_TARGET = int(abi['pure_target'], 16) if 'pure_target' in abi else slots[214][0]
pure = {i for i, (t, _) in enumerate(slots) if t == PURE_TARGET}
renames = []
for base, (name, suffix) in abi['names'].items():
    mangled = f'_ZN25IOMobileFramebufferLegacy{len(name)}{name}{suffix}'
    slot = abi['methods'].get(base) or int(base[len('opaque'):])
    require(discriminator(mangled) == slots[slot][1], f'Reviewed name {name} has the diversity of slot {slot}')
    renames.append(f'#define {base} {name}\n')
leaves = ' '.join(f'LEAF({i})' for i in abi['leaves'])
header = f'''// SPDX-License-Identifier: BSD-2-Clause-Patent
// Opaque ABI storage for the original iPadOS 27 (24A446) class, generated from {ABI_PATH.name}. Each original slot is declared
// under a name whose pointer-authentication discriminator is the original slot's diversity (the names below), so original
// callers authenticate the owned subclass's entries. Only qualified base prototypes may be called from source.
#pragma once
#include <IOKit/IOService.h>
#include <libkern/libkern.h>
extern "C" OSObject *native_legacy_default_surface_create(OSObject *,uint32_t,uint32_t);
struct OriginalLegacySwapRequest;
struct OriginalLegacyStateRequest {{uint32_t skipRequested,requested,skipPowered,powered;uint8_t changed;uint8_t pad[11];}};
static constexpr unsigned kLegacyCurrentSwap={D['current']},kLegacyPendingHead={D['head']};
static constexpr unsigned kLegacyVsyncClients={D['vsync_clients']};
static constexpr unsigned kLegacyRequested={D['requested']},kLegacyPowered={D['powered']};
static constexpr unsigned kRequestRect0={R['rect0']},kRequestRect1={R['rect1']},kRequestMasks={R['masks']},kRequestOptions={R['options']},kRequestDims={R['dims']},kRequestSurfaces={R['surfaces']},kRequestNext={R['next']};
#define NATIVE_LEGACY_LEAVES(LEAF) {leaves}
#define NATIVE_LEGACY_DEFAULT_SURFACE 1
#define NATIVE_LEGACY_CANCEL_SWAPS 1
#define NATIVE_LEGACY_BOOT_SCANOUT_REQUESTED 1
#define NATIVE_LEGACY_EXTERNAL_DISPLAY 1
#define NATIVE_LEGACY_SURFACE_ID 1
#define NATIVE_LEGACY_COMPLETION_CLOCK 1
static constexpr unsigned kLegacyDefaultSurface={D['default_surface']};
static constexpr unsigned kLegacyDigitalState={D['digital_state']}, kLegacyHpdClients={D['hpd_clients']};
{''.join(renames)}class IOMobileFramebufferLegacy : public IOService {{
 OSDeclareAbstractStructors(IOMobileFramebufferLegacy)
 unsigned char originalPrivate[{abi['instance_size']}-sizeof(IOService)];
public:
 bool installDefaultSurface(uint32_t width,uint32_t height) {{
  auto self=reinterpret_cast<unsigned char *>(this);
  OSObject *root=nullptr,*surface=nullptr;
  memcpy(&surface,self+kLegacyDefaultSurface,sizeof(surface));
  if(surface)return true;
  memcpy(&root,self+{D['surface_root']},sizeof(root));
  if(!root)return false;
  surface=native_legacy_default_surface_create(root,width,height);
  if(!surface)return false;
  // Transfer the factory reference to the family; its stop path releases this field.
  memcpy(self+kLegacyDefaultSurface,&surface,sizeof(surface));
  return true;
 }}
 bool replaceDefaultSurface(uint32_t width,uint32_t height) {{
  auto self=reinterpret_cast<unsigned char *>(this);
  OSObject *previous=nullptr,*root=nullptr;
  uint32_t oldWidth=0,oldHeight=0;
  memcpy(&previous,self+kLegacyDefaultSurface,sizeof(previous));
  memcpy(&oldWidth,self+{D['width']},sizeof(oldWidth));
  memcpy(&oldHeight,self+{D['height']},sizeof(oldHeight));
  if(previous && oldWidth==width && oldHeight==height)return true;
  memcpy(&root,self+{D['surface_root']},sizeof(root));
  if(!root)return false;
  OSObject *surface=native_legacy_default_surface_create(root,width,height);
  if(!surface)return false;
  memcpy(self+kLegacyDefaultSurface,&surface,sizeof(surface));
  if(previous)previous->release();
  return true;
 }}
 void installBootDimensions(uint32_t width,uint32_t height) {{
  memcpy(reinterpret_cast<unsigned char *>(this)+{D['width']},&width,4);memcpy(reinterpret_cast<unsigned char *>(this)+{D['height']},&height,4);
 }}
 const OriginalLegacySwapRequest *pendingSwapRequest() const {{
  const OriginalLegacySwapRequest *request=nullptr;
  memcpy(&request,reinterpret_cast<const unsigned char *>(this)+{D['head']},sizeof(request));return request;
 }}
 const OriginalLegacySwapRequest *queuedAfter(const OriginalLegacySwapRequest *request) const {{
  if(!request)return nullptr;
  const OriginalLegacySwapRequest *next=nullptr;
  memcpy(&next,reinterpret_cast<const unsigned char *>(request)+kRequestNext,sizeof(next));return next;
 }}
 // Tail queue: head {D['head']}, tail pointer {D['tail']}, each request's next {R['next']} and previous-link {R['prev']}; the head moves
 // to the current-swap slot {D['current']} for the original completion body.
 bool activateOnlyPendingSwap(const OriginalLegacySwapRequest *request) {{
  auto self=reinterpret_cast<unsigned char *>(this);
  auto bytes=reinterpret_cast<const unsigned char *>(request);
  const void *current=nullptr,*head=nullptr,*tail=nullptr,*next=nullptr,*previous=nullptr;
  memcpy(&current,self+{D['current']},8);memcpy(&head,self+{D['head']},8);memcpy(&tail,self+{D['tail']},8);
  if(!request || current || head!=request)return false;
  memcpy(&next,bytes+{R['next']},8);memcpy(&previous,bytes+{R['prev']},8);
  if(previous!=self+{D['head']})return false;
  if(next) {{
   const void *link=self+{D['head']};
   memcpy(const_cast<unsigned char *>(reinterpret_cast<const unsigned char *>(next))+{R['prev']},&link,8);
  }} else if(tail!=bytes+{R['next']})return false;
  memcpy(self+{D['current']},&request,8);
  if(next) {{memcpy(self+{D['head']},&next,8);}}
  else {{const void *empty=nullptr,*emptyTail=self+{D['head']};memcpy(self+{D['head']},&empty,8);memcpy(self+{D['tail']},&emptyTail,8);}}
  return true;
 }}
 void free() override;
 bool init(OSDictionary *properties=nullptr) override;
 IOReturn setProperties(OSObject *) override;
 void systemWillShutdown(IOOptionBits) override;
 IOService *probe(IOService *,SInt32 *) override;
 bool start(IOService *) override;
 void stop(IOService *) override;
 IOWorkLoop *getWorkLoop() const override;
 IOReturn newUserClient(task_t,void *,UInt32,IOUserClient **) override;
 IOReturn setPowerState(unsigned long,IOService *) override;
'''
for i in range(BASE, len(slots)):
    if i in by_slot:
        header += f' virtual {PROTOTYPES[by_slot[i]]};\n'
    elif i in pure:
        header += f' virtual __attribute__((noreturn)) void opaque{i}()=0;\n'
    else:
        header += f' virtual __attribute__((deprecated("Unclassified ABI: never call from source"))) void opaque{i}();\n'
header += f'}};\nstatic_assert(sizeof(IOMobileFramebufferLegacy)=={abi["instance_size"]},"Actual original instance extent");\n'
require(len(slots) == 379 and len(renames) == 211, 'Complete 24A446 Legacy framebuffer fixture')
(OUT / 'OriginalLegacyFramebufferABI.h').write_text(header)
subprocess.run(['python3', ROOT / 'scripts/build-arm-driver.py', 'NativeLegacyDisplay',
                '--native-legacy-display-source', str(staged_source)], check=True, timeout=300)



def macho(data):
    """Load commands, segments and sections of an arm64e relocatable object."""
    magic, cpu, _, _, count = struct.unpack_from('<5I', data)
    require(magic == 0xfeedfacf and cpu == 0x100000c, 'arm64 Mach-O object')
    commands, segments, offset = [], [], 32
    for _ in range(count):
        command, size = struct.unpack_from('<2I', data, offset)
        commands.append((command, offset, size))
        if command == 0x19:
            nsects = struct.unpack_from('<I', data, offset + 64)[0]
            sections = []
            for i in range(nsects):
                at = offset + 72 + 80 * i
                va, length, fileoff = struct.unpack_from('<QQI', data, at + 32)
                sections.append({'name': data[at:at + 16].rstrip(b'\0').decode(), 'va': va, 'size': length,
                                 'fileoff': fileoff, 'command_offset': at})
            segments.append({'sections': sections})
        offset += size
    return {'commands': commands, 'segments': segments}


def object_symbols(data):
    commands = macho(data)['commands']
    st = next(p for c, p, _ in commands if c == 2)
    sy, count, strings, _ = struct.unpack_from('<4I', data, st + 8)
    found = []
    for i in range(count):
        ix, kind, _, _, va = struct.unpack_from('<IBBHQ', data, sy + i * 16)
        found.append((data[strings + ix:data.index(b'\0', strings + ix)].decode(), va, kind))
    return found


def object_vtable(data, found, name, count):
    va = next(v for n, v, _ in found if n == name)
    entries = {}
    for segment in macho(data)['segments']:
        for sec in segment['sections']:
            if sec['va'] <= va < sec['va'] + sec['size']:
                ro, rc = struct.unpack_from('<2I', data, sec['command_offset'] + 56)
                for i in range(rc):
                    offset, bits = struct.unpack_from('<2I', data, ro + i * 8)
                    if bits >> 27 & 1 and bits >> 25 & 3 == 3 and bits >> 28 == 11:
                        entries[sec['va'] + offset] = (found[bits & 0xffffff][0],
                                                       struct.unpack_from('<Q', data, sec['fileoff'] + offset)[0])
    return [entries.get(va + 16 + i * 8) for i in range(count)]


obj = OUT / 'NativeLegacyDisplay.o'
raw = obj.read_bytes()
image = macho(raw)
st = next(p for c, p, _ in image['commands'] if c == 2)
sy, count, strings, _ = struct.unpack_from('<4I', raw, st + 8)
symbols = []
for i in range(count):
    ix, kind, section, _, va = struct.unpack_from('<IBBHQ', raw, sy + i * 16)
    symbols.append((raw[strings + ix:raw.index(b'\0', strings + ix)].decode(), va, kind))
vtable = next(va for name, va, _ in symbols if name == '__ZTV19NativeLegacyDisplay')
entries = {}
for segment in image['segments']:
    for sec in segment['sections']:
        if sec['va'] <= vtable < sec['va'] + sec['size']:
            ro, rc = struct.unpack_from('<2I', raw, sec['command_offset'] + 56)
            for i in range(rc):
                offset, bits = struct.unpack_from('<2I', raw, ro + i * 8)
                # extern, 8 bytes, ARM64_RELOC_AUTHENTICATED_POINTER
                if bits >> 27 & 1 and bits >> 25 & 3 == 3 and bits >> 28 == 11:
                    word = struct.unpack_from('<Q', raw, sec['fileoff'] + offset)[0]
                    entries[sec['va'] + offset] = (symbols[bits & 0xffffff][0], word)
compiled = [entries.get(vtable + 16 + i * 8) for i in range(len(slots))]
require(all(compiled) and vtable + 16 + len(slots) * 8 not in entries, f'Exact owned {len(slots)}-entry vtable')
for i, (name, word) in enumerate(compiled):
    require(word >> 63 and word >> 48 & 1 and word >> 49 & 3 == 0 and (word >> 32) & 0xffff == slots[i][1],
            f'Slot {i} ({name}) signed with IA, address diversity and the original diversity {slots[i][1]:#x}')
family = range(*(int(x, 16) for x in abi['family_text'])) if 'family_text' in abi else range(0xfffffe000a27c000, 0xfffffe000a29a000)
bindings = {name: int(va, 16) + slide for name, va in abi['bindings'].items()}
owned, native = [], []
for i, (name, _) in enumerate(compiled):
    if name.startswith(('__ZN19NativeLegacyDisplay', '__ZNK19NativeLegacyDisplay')):
        owned.append(i)
    elif '25IOMobileFramebufferLegacy' in name:
        require(i not in pure, f'No unresolved original abstract target at slot {i}')
        require(bindings.get(name, slots[i][0] + slide) == slots[i][0] + slide, 'One original address per name')
        bindings[name] = slots[i][0] + slide
    else:
        require(i < BASE and slots[i][0] not in family, f'Slot {i} ({name}) is inherited unchanged by the original family')
        native.append(i)
require(pure <= set(owned), 'Every original abstract slot is implemented by the owned backend')
undefined = {n for n, _, k in symbols if k == 1 and 'IOMobileFramebufferLegacy' in n}
require(undefined <= set(bindings), 'Every original-class import is bound: ' + ', '.join(sorted(undefined - set(bindings))))

asm = OUT / 'original-bindings.S'
# Absolute symbols get no fixup: a pointer to one is neither signed nor moved. Every original function is therefore reached through
# an owned stub in kernel text (the vtable signs and moves it like any native code), whose branch lands on the original. Data
# symbols are reached through GOT entries, which keep their absolute value.
DATA = {'__ZN25IOMobileFramebufferLegacy10gMetaClassE', '__ZTV25IOMobileFramebufferLegacy'}
text, addresses = '.text\n.p2align 2\n', ''
for name, va in sorted(bindings.items()):
    target = f'{va:#x}'
    if name in DATA:
        # Reached through GOT entries: plain pointers that the emitter does not move.
        addresses += f'.globl {name}\n.set {name}, {va:#x}\n'
    else:
        # The absolute target lives in the other object, so the branch stays a relocation the linker resolves.
        addresses += f'.globl {name}.original\n.set {name}.original, {target}\n'
        text += f'.globl {name}\n{name}:\n bti c\n b {name}.original\n'
asm.write_text(text)
(OUT / 'original-addresses.S').write_text(addresses)
sdk = run(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()
run(['xcrun', 'clang', '-target', TRIPLE, '-isysroot', sdk, '-c', asm, '-o', OUT / 'original-bindings.o'])
run(['xcrun', 'clang', '-target', TRIPLE, '-isysroot', sdk, '-c', OUT / 'original-addresses.S', '-o', OUT / 'original-addresses.o'])
objcopy = os.environ.get('MUYU_LLVM_OBJCOPY')
if not objcopy:
    objcopy = Path(run(['brew', '--prefix', 'llvm'], text=True).strip()) / 'bin/llvm-objcopy'
late = OUT / 'NativeLegacyDisplay.late.o'
run([objcopy, '--remove-section=__DATA,__mod_init_func', '--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp', obj, late])

# The board probe and the owned support code, compiled with the kernel's own C++ flags.
r = json.loads((ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json').read_text().strip().rstrip(','))
source = ROOT / 'kits/muyu/LegacyDisplayProbe27.cpp'


def compile_probe(record, src, dst, flags):
    cmd, args, i = [], record['arguments'], 0
    while i < len(args):
        value = args[i]
        if value == record['file']:
            cmd.append(str(src))
        elif value == '-o':
            cmd += ['-o', str(dst)]
            i += 1
        elif value in ('-MF', '-MT', '-MJ'):
            i += 1
        elif value == '-Xclang' and args[i + 1].startswith('-W'):
            i += 1
        elif not value.startswith('-W'):
            cmd.append(value)
        i += 1
    cmd += ['-Wall', '-Wextra', '-Werror', *flags, '-I', str(ROOT / '.cache/xnu-work/osfmk'),
            '-I', str(OUT), '-iquote', str(ROOT / 'scripts')]
    subprocess.run(cmd, cwd=record['directory'], check=True, timeout=300)


def compile_cpp(src, dst, *flags):
    compile_probe(r, src, dst, ['-Wno-unused-parameter', '-Wno-unnecessary-virtual-specifier', '-Wno-c99-designator',
                                 '-Wno-reorder-init-list', '-Wno-deprecated-enum-enum-conversion', *flags])

compile_cpp(source, OUT / 'LegacyDisplayProbe.o')
support = OUT / 'LegacyDisplaySupport27.cpp'
support.write_text('''// SPDX-License-Identifier: BSD-2-Clause-Patent
// Generated by build-gop-legacy-display-27.py. The iPadOS 27 IOSurface has no allocation-size getter: bound the copy by the
// surface's memory descriptor instead. Board probes not yet built for iPadOS 27 start nothing.
#include <IOKit/IOMemoryDescriptor.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSNumber.h>
extern "C" IOMemoryDescriptor *native_legacy_surface_descriptor(OSObject *);
extern "C" OSObject *native_legacy_surface_create(OSObject *,void *,OSDictionary *);
extern "C" IOReturn native_legacy_surface_allocate(OSObject *);
extern "C" uint64_t native_legacy_surface_width(OSObject *),native_legacy_surface_height(OSObject *);
extern "C" uint64_t native_legacy_surface_stride(OSObject *);
extern "C" uint32_t native_legacy_surface_format(OSObject *),native_legacy_surface_planes(OSObject *);
extern "C" OSObject *native_legacy_default_surface_create(OSObject *root,uint32_t width,uint32_t height) {
    if(!root || !width || !height || width>16384 || height>16384)return nullptr;
    const uint64_t stride=(uint64_t(width)*4+127)&~uint64_t(127);
    const uint64_t bytes=(stride*height+4095)&~uint64_t(4095);
    OSDictionary *properties=OSDictionary::withCapacity(6);
    if(!properties)return nullptr;
    const char *keys[]={"IOSurfaceWidth","IOSurfaceHeight","IOSurfaceBytesPerRow",
                        "IOSurfaceBytesPerElement","IOSurfacePixelFormat","IOSurfaceAllocSize"};
    const uint64_t values[]={width,height,stride,4,0x42475241,bytes};
    bool valid=true;
    for(unsigned i=0;i<6 && valid;++i) {
        OSNumber *number=OSNumber::withNumber(values[i],64);
        valid=number && properties->setObject(keys[i],number);
        if(number)number->release();
    }
    OSObject *surface=valid?native_legacy_surface_create(root,nullptr,properties):nullptr;
    properties->release();
    if(!surface){printf("sheng-fb: default surface factory failed\\n");return nullptr;}
    IOReturn status=native_legacy_surface_allocate(surface);
    IOMemoryDescriptor *memory=native_legacy_surface_descriptor(surface);
    valid=status==kIOReturnSuccess && memory && memory->getLength()>=bytes &&
          native_legacy_surface_width(surface)==width && native_legacy_surface_height(surface)==height &&
          native_legacy_surface_stride(surface)==stride && native_legacy_surface_format(surface)==0x42475241 &&
          native_legacy_surface_planes(surface)==0;
    printf("sheng-fb: default surface %p status 0x%x valid %u %ux%u stride %llu bytes %llu\\n",
           surface,status,valid,width,height,stride,bytes);
    if(!valid){surface->release();return nullptr;}
    return surface;
}
extern "C" uint64_t native_legacy_surface_allocation(OSObject *surface) {
    IOMemoryDescriptor *memory=native_legacy_surface_descriptor(surface);return memory?memory->getLength():0;
}
''')
compile_cpp(support, OUT / 'LegacyDisplaySupport27.o')
process_record = json.loads((ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT/startup.o.json').read_text().strip().rstrip(','))
process_sources = [source.with_name(name) for name in ('BootProcessProbe.c', 'BootUiTraceProbe.c')]
process_objects = [OUT / src.with_suffix('.o').name for src in process_sources]
for src, dst in zip(process_sources, process_objects):
    compile_probe(process_record, src, dst, ['-mgeneral-regs-only', '-DMUYU_LINK_BOOT_UI_TRACE=1'])
s0_object = OUT / 'SmpS0Probe.o'
compile_probe(process_record, source.with_name('SmpS0Probe.c'), s0_object, ['-mgeneral-regs-only'])
subprocess.run(['python3', ROOT / 'scripts/build-arm-driver.py', 'NativeGOPPresenter'], check=True, timeout=300)
gop = ROOT / 'build/native-gop-presenter'
gop_late = gop / 'NativeGOPPresenter.late.o'
run([objcopy, '--remove-section=__DATA,__mod_init_func', '--globalize-symbol=__GLOBAL__sub_I_NativeGOPPresenter.cpp',
     gop / 'NativeGOPPresenter.o', gop_late])

# Bind only the Muyu button service, without the old touch or synthetic-key device.
# Adapted from the 24A446 HID binding in UniXNU-sheng c8f92b2.
hid_fixture = ABI_PATH.with_name('hid-device.json')
hid_abi = json.loads(hid_fixture.read_text())
require(all(hid_abi[k] == abi[k] for k in ('kernelcache_sha256', 'collection_slide')), 'HID fixture must match display collection')
profile_path = os.environ.get('UNIXNU_OS_PROFILE')
require(profile_path, 'The resolved kernel build must provide UNIXNU_OS_PROFILE')
profile = tomllib.loads(Path(profile_path).read_text(encoding='utf-8'))
hid_pin, = (s['commit'] for s in profile['source'] if s['name'] == 'IOHIDFamily')
hid_repo = ROOT / 'refer/IOHIDFamily'
require(run(['git', '-C', hid_repo, 'rev-parse', 'HEAD'], text=True).strip() == hid_pin and
        not run(['git', '-C', hid_repo, 'status', '--porcelain', '--untracked-files=all'], text=True).strip(),
        'Expected the clean IOHIDFamily source pinned by the OS profile')
hid_include = OUT / 'hid-include'
for subdir, target in (('IOHIDFamily', 'hid'), ('IOHIDSystem/IOKit/hidsystem', 'hidsystem')):
    headers = list((hid_repo / subdir).glob('*.h'))
    require(headers, f'Missing {subdir} headers')
    dest = hid_include / 'IOKit' / target
    dest.mkdir(parents=True, exist_ok=True)
    for header_file in headers:
        shutil.copyfile(header_file, dest / header_file.name)
mac_sdk = Path(run(['xcrun', '--sdk', 'macosx', '--show-sdk-path'], text=True).strip())
buttons_source = source.with_name('Buttons27.cpp')
buttons_obj = OUT / 'Buttons27.o'
nvt_dir = ROOT / 'drivers/ShengNovatekTouch'
geni_dir = ROOT / 'drivers/QcomGeniSpi'
from muyu_touch27_input import FIRMWARE_SHA256, FIRMWARE_BYTES, TIANMA_SHA256
firmware = ROOT / '.cache/firmware/novatek/novatek_nt36532_n81a_fw_csot.bin'
if os.environ.get('XNU_NATIVE_ADRENO', '0') == '1':
    firmware = ROOT / '.cache/firmware/novatek/novatek_nt36532_o81_fw_tm.bin'
    FIRMWARE_SHA256 = TIANMA_SHA256
require(firmware.is_file() and firmware.stat().st_size == FIRMWARE_BYTES and sha(firmware) == FIRMWARE_SHA256,
        'Missing the pinned Novatek firmware input for this build profile')
run(['python3', ROOT / 'scripts/gen-touch-firmware.py', firmware])
touch_c = [geni_dir / 'GeniSpi.c', nvt_dir / 'NvtProtocol.c', nvt_dir / 'NvtTouchCore.c', ROOT / 'build/native-touch/NvtFirmware.c']
touch_objects = []
for src in touch_c:
    dst = OUT / (src.stem + '.o')
    compile_probe(process_record, src, dst, ['-mgeneral-regs-only'])
    touch_objects.append(dst)
nvt_obj, nvt_late = OUT / 'NativeNovatekTouch.o', OUT / 'NativeNovatekTouch.late.o'
compile_cpp(nvt_dir / 'NativeNovatekTouch.cpp', nvt_obj, '-DMUYU_TOUCH27=1', '-I', str(geni_dir),
            '-I', str(source.parent), '-Wno-deprecated-declarations')
run([objcopy, '--remove-section=__DATA,__mod_init_func', '--globalize-symbol=__GLOBAL__sub_I_NativeNovatekTouch.cpp',
     nvt_obj, nvt_late])
touch_objects.append(nvt_late)
compile_cpp(buttons_source, buttons_obj, '-Wno-deprecated-declarations', '-I', str(hid_include),
            '-I', str(nvt_dir),
            '-idirafter', str(mac_sdk / 'System/Library/Frameworks/Kernel.framework/Versions/A/Headers'))
hid_raw = buttons_obj.read_bytes()
hid_image = macho(hid_raw)
symtab = next(p for c, p, _ in hid_image['commands'] if c == 2)
sy, count, strings, _ = struct.unpack_from('<4I', hid_raw, symtab + 8)
hid_symbols = []
for i in range(count):
    ix, kind, _, _, va = struct.unpack_from('<IBBHQ', hid_raw, sy + i * 16)
    hid_symbols.append((hid_raw[strings + ix:hid_raw.index(b'\0', strings + ix)].decode(), va, kind))
hid_vtable = next(va for name, va, kind in hid_symbols if name == '__ZTV14MuyuButtonsHID' and kind != 1)
hid_entries = {}
for segment in hid_image['segments']:
    for sec in segment['sections']:
        if sec['va'] <= hid_vtable < sec['va'] + sec['size']:
            ro, rc = struct.unpack_from('<2I', hid_raw, sec['command_offset'] + 56)
            for i in range(rc):
                off, bits = struct.unpack_from('<2I', hid_raw, ro + i * 8)
                if bits >> 27 & 1 and bits >> 25 & 3 == 3 and bits >> 28 == 11:
                    hid_entries[sec['va'] + off] = (hid_symbols[bits & 0xffffff][0],
                                                   struct.unpack_from('<Q', hid_raw, sec['fileoff'] + off)[0])
hid_slots = [(int(t, 16), int(d, 16)) for t, d in hid_abi['slots']]
require(len(hid_slots) == 207 and int(hid_abi['instance_size'], 16) == 0xd0, 'Expected reviewed IOHIDDevice layout')
hid_bindings = {name: int(va, 16) + slide for name, va in hid_abi['bindings'].items()}
hid_slot_imports = {}
for i, (target, diversity) in enumerate(hid_slots):
    entry = hid_entries.get(hid_vtable + 16 + 8 * i)
    require(entry, f'MuyuButtonsHID: missing signed slot {i}')
    name, word = entry
    require(word >> 63 and word >> 48 & 1 and word >> 49 & 3 == 0 and (word >> 32) & 0xffff == diversity,
            f'MuyuButtonsHID: slot {i} ({name}) must have original IA diversity {diversity:#x}')
    if '11IOHIDDevice' in name:
        require(target != PURE_TARGET and hid_bindings.setdefault(name, target + slide) == target + slide,
                f'MuyuButtonsHID: inconsistent base method {name}')
        hid_slot_imports[name] = i
for name in sorted({n for n, _, k in hid_symbols if k == 1 and '11IOHIDDevice' in n} - hid_bindings.keys()):
    matches = [i for i, (_, d) in enumerate(hid_slots) if d == discriminator(name[1:])]
    require(len(matches) == 1 and hid_slots[matches[0]][0] != PURE_TARGET,
            f'{name}: must resolve to one nonabstract IOHIDDevice slot')
    hid_slot_imports[name] = matches[0]
    hid_bindings[name] = hid_slots[matches[0]][0] + slide
require('__ZN11IOHIDDevice10handleOpenEP9IOServicejPv' in hid_slot_imports, 'Missing original HID handleOpen')
observer_fixture = ABI_PATH.with_name('hid-event-observer.json')
observer_abi = json.loads(observer_fixture.read_text())
require(observer_abi['kernelcache_sha256'] == abi['kernelcache_sha256'], 'HID observer fixture must match display collection')
hid_bindings.update({name: int(entry['target'], 16) + slide for name, entry in observer_abi['bindings'].items()})
hid_data = {'__ZN11IOHIDDevice10gMetaClassE', '__ZTV11IOHIDDevice'}
hid_text, hid_addresses = '.text\n.p2align 2\n', ''
for name, va in sorted(hid_bindings.items()):
    if name in hid_data:
        hid_addresses += f'.globl {name}\n.set {name}, {va:#x}\n'
    else:
        hid_addresses += f'.globl {name}.original\n.set {name}.original, {va:#x}\n'
        hid_text += f'.globl {name}\n{name}:\n bti c\n b {name}.original\n'
hid_objects = []
for stem, contents in (('hid-bindings', hid_text), ('hid-addresses', hid_addresses)):
    hid_asm = OUT / (stem + '.S')
    hid_asm.write_text(contents)
    hid_objects.append(OUT / (stem + '.o'))
    run(['xcrun', 'clang', '-target', TRIPLE, '-isysroot', sdk, '-c', hid_asm, '-o', hid_objects[-1]])
buttons_late = OUT / 'Buttons27.late.o'
run([objcopy, '--remove-section=__DATA,__mod_init_func', '--globalize-symbol=__GLOBAL__sub_I_Buttons27.cpp',
     buttons_obj, buttons_late])
backlight_source = source.with_name('AppleARMBacklight.cpp')
backlight_obj = OUT / 'AppleARMBacklight.o'
compile_cpp(backlight_source, backlight_obj, '-Oz')
backlight_late = OUT / 'AppleARMBacklight.late.o'
run([objcopy, '--remove-section=__DATA,__mod_init_func', '--globalize-symbol=__GLOBAL__sub_I_AppleARMBacklight.cpp',
     backlight_obj, backlight_late])
backlight_probe_obj = OUT / 'BacklightProbe.o'
compile_cpp(source.with_name('BacklightProbe.cpp'), backlight_probe_obj)
wake_buttons_obj = OUT / 'ButtonProbeMuyu.o'
compile_cpp(source.with_name('ButtonProbeMuyu.cpp'), wake_buttons_obj)
sleep_obj = OUT / 'UkeSleep.o'
compile_cpp(source.with_name('UkeSleep.cpp'), sleep_obj, '-I', str(ROOT / 'drivers/ArmCpu'))
sleep_stubs_obj = OUT / 'MuyuSleepStubs.o'
compile_cpp(source.with_name('MuyuSleepStubs.cpp'), sleep_stubs_obj)

hid_report = dict(source_pin=hid_pin, fixture_sha256=sha(hid_fixture), object_sha256=sha(buttons_obj),
                  button_profile='keyboard-consumer-report2',
                  virtual_entries=len(hid_slots), slot_imports=hid_slot_imports,
                  bindings={n: hex(v) for n, v in hid_bindings.items()})

# uke 24A446 GPU baseline: compile the board power probe and its boot-latency
# tracer. GpuPowerProbe provides the strong sheng_gpu_power_probe referenced by
# LegacyDisplayProbe27 and the GX/CX power sequence the NativeAdreno driver
# expects. It is compiled only on the GPU branch/configuration.
gpu_power_obj = OUT / 'GpuPowerProbe.o'
compile_cpp(ROOT / 'kits/muyu/GpuPowerProbe.cpp', gpu_power_obj,
            *tuple(x for d in ('drivers/Adreno740', 'kits/ArmSmmu4K', 'kits/AdrenoFirmware',
                               'kits/AdrenoPM4', 'kits/Sm7675Platform', 'build/sheng-gmu',
                               'build/sheng-gpu-smmu') for x in ('-I', str(ROOT / d))))
gpu_memory_pool_obj = OUT / 'GpuMemoryPool.o'
compile_cpp(ROOT / 'kits/muyu/GpuMemoryPool.cpp', gpu_memory_pool_obj)
display_stubs_obj = OUT / 'LegacyDisplayStubs.o'
compile_probe(process_record, ROOT / 'kits/muyu/LegacyDisplayStubs.c', display_stubs_obj,
              ['-mgeneral-regs-only', '-Wno-unused-parameter'])
boot_latency_stub_obj = OUT / 'MuyuBootLatencyStub.o'
compile_probe(process_record, ROOT / 'kits/muyu/MuyuBootLatencyStub.c', boot_latency_stub_obj,
              ['-mgeneral-regs-only', '-Wno-unused-parameter'])
thermal_probe_obj = ROOT / 'build/muyu-thermal/MuyuThermalProbe.o'
run(['python3', ROOT / 'scripts/build-muyu-thermal.py'])
cpufreq_obj = OUT / 'CpuFreqProbe.o'
compile_cpp(ROOT / 'kits/muyu/CpuFreqProbe.cpp', cpufreq_obj)

# Owned AppleKeyStore (AppleKeyStoreState) + the sheng-aks state provider.  The 17-line
# build wired these; without them sheng-aks=1/sheng-aks-sls=* have no effect and
# PreBoard/SpringBoard asks for a passcode forever (board.toml comments).
keystore_obj = OUT / 'KeyStoreProbe.o'
compile_cpp(ROOT / 'kits/muyu/KeyStoreProbe.cpp', keystore_obj)
run(['python3', ROOT / 'scripts/build-arm-driver.py', 'AppleKeyStoreState'])
keyevents = ROOT / 'build/native-keystore-events'
keyevents_late = keyevents / 'AppleKeyStoreState.late.o'
run([objcopy, '--remove-section=__DATA,__mod_init_func',
     '--globalize-symbol=__GLOBAL__sub_I_NativeKeyStoreEvents.cpp',
     keyevents / 'AppleKeyStoreState.o', keyevents_late])

KITS = ROOT / 'kits/muyu'
# In the generated build tree, this repository's package/ is exposed as
# kits/muyu. Use those board-owned protocol cores so USB and power share one
# ABI; the Sm7675Platform component remains included but cannot link a second
# ADSP/PMIC GLINK or QcomDwc3 copy.
remoteproc = KITS

usb_abi = json.loads(Path(__file__).resolve().with_name('usb-xdci-24A446.json').read_text())
usb_slots = [(int(t, 16), int(d, 16)) for t, d in usb_abi['slots']]
usb_methods = {int(k): v for k, v in usb_abi['methods'].items()}
usb_pure = {i for i, (t, _) in enumerate(usb_slots) if t == slots[214][0]}
USB = KITS / 'QcomDwc3'
require((USB / 'QcomDwc3.cpp').exists(), 'QcomDwc3 module directory')
USB_OUT = OUT / 'qcom-dwc3'
USB_OUT.mkdir(parents=True, exist_ok=True)
usb_names = ({int(k): v for k, v in usb_abi['macros'].items()} if 'macros' in usb_abi else
             {179: 'XDCI_KEEP_CONFIGURATIONS', 197: 'XDCI_CONNECTION_DONE', 227: 'XDCI_DESIRED_POWER',
              258: 'XDCI_UPDATE_REGISTER_FIELD',
              267: 'XDCI_TRANSPORT_ACTIVE', 268: 'XDCI_POWER_ON',
              269: 'XDCI_POWER_OFF', 270: 'XDCI_PARAMETERS', 275: 'XDCI_CONTROLLER_RESET', 277: 'XDCI_PERIODIC_USAGE',
              278: 'XDCI_PERIODIC_SET'})
usb_header = '''// Generated from the reviewed AppleUSBXDCI fixture; opaque private storage only.
#pragma once
#include <IOKit/IOService.h>
'''
for slot, macro in usb_names.items():
    usb_header += f'#define {macro} {usb_methods[slot]["name"]}\n'
usb_header += f'''class AppleUSBXDCI : public IOService {{
 OSDeclareAbstractStructors(AppleUSBXDCI)
 unsigned char originalPrivate[{usb_abi['instance_size']}-sizeof(IOService)];
public:
 void free() override;
 bool init(OSDictionary *properties=nullptr) override;
 IOReturn setProperties(OSObject *) override;
 bool start(IOService *) override;
 void stop(IOService *) override;
 bool terminate(IOOptionBits options=0) override;
 IOWorkLoop *getWorkLoop() const override;
 IOReturn callPlatformFunction(const OSSymbol *,bool,void *,void *,void *,void *) override;
 IOReturn setPowerState(unsigned long,IOService *) override;
 unsigned long maxCapabilityForDomainState(IOPMPowerFlags) override;
 unsigned long initialPowerStateForDomainState(IOPMPowerFlags) override;
 IOReturn powerStateWillChangeTo(IOPMPowerFlags,unsigned long,IOService *) override;
 IOReturn powerStateDidChangeTo(IOPMPowerFlags,unsigned long,IOService *) override;
'''
for i in range(usb_abi.get('base_slots', 168), len(usb_slots)):
    m = usb_methods[i]
    suffix = '=0' if i in usb_pure else ''
    usb_header += f' virtual {m["returns"]} {m["name"]}({m["parameters"]}){suffix};\n'
usb_header += f'}};\nstatic_assert(sizeof(AppleUSBXDCI)=={usb_abi["instance_size"]},"Original controller instance size");\n'
(USB_OUT / 'OriginalUsbXdciABI.h').write_text(usb_header)
# Host mode: the native subclass of the original AppleUSBXHCI, in the same object. IOService slots the original overrides are declared so
# that the native vtable reaches them.
xhci_abi = json.loads(Path(__file__).resolve().with_name('usb-xhci-24A446.json').read_text())
xhci_slots = [(int(t, 16), int(d, 16)) for t, d in xhci_abi['slots']]
xhci_methods = {int(k): v for k, v in xhci_abi['methods'].items()}
xhci_names = ({int(k): v for k, v in xhci_abi['macros'].items()} if 'macros' in xhci_abi else
              {188: 'XHCI_DESIRED_POWER', 315: 'XHCI_READ64', 317: 'XHCI_WRITE64'})
xhci_header = '''// Generated from the reviewed AppleUSBXHCI fixture; opaque private storage only.
#pragma once
#include <IOKit/IOService.h>
class IOFilterInterruptEventSource;
'''
for slot, macro in xhci_names.items():
    xhci_header += f'#define {macro} {xhci_methods[slot]["name"]}\n'
xhci_header += f'''class AppleUSBXHCI : public IOService {{
 OSDeclareAbstractStructors(AppleUSBXHCI)
 unsigned char originalPrivate[{xhci_abi['instance_size']}-sizeof(IOService)];
public:
 void free() override;
 bool init(OSDictionary *properties=nullptr) override;
 IOReturn setProperties(OSObject *) override;
 bool didTerminate(IOService *,IOOptionBits,bool *) override;
 void systemWillShutdown(IOOptionBits) override;
 void registerService(IOOptionBits options=0) override;
 bool start(IOService *) override;
 void stop(IOService *) override;
 bool open(IOService *,IOOptionBits options=0,void *arg=nullptr) override;
 void close(IOService *,IOOptionBits options=0) override;
 bool handleOpen(IOService *,IOOptionBits,void *) override;
 void handleClose(IOService *,IOOptionBits) override;
 bool handleIsOpen(const IOService *) const override;
 bool terminate(IOOptionBits options=0) override;
 bool matchPropertyTable(OSDictionary *,SInt32 *) override;
 bool attach(IOService *) override;
 IOWorkLoop *getWorkLoop() const override;
 IOReturn message(UInt32,IOService *,void *arg=nullptr) override;
 void PMstop() override;
 IOReturn setPowerState(unsigned long,IOService *) override;
 unsigned long maxCapabilityForDomainState(IOPMPowerFlags) override;
 unsigned long initialPowerStateForDomainState(IOPMPowerFlags) override;
 IOReturn powerStateWillChangeTo(IOPMPowerFlags,unsigned long,IOService *) override;
 IOReturn powerStateDidChangeTo(IOPMPowerFlags,unsigned long,IOService *) override;
'''
for i in range(xhci_abi.get('base_slots', 168), len(xhci_slots)):
    m = xhci_methods[i]
    xhci_header += f' virtual {m["returns"]} {m["name"]}({m["parameters"]});\n'
xhci_header += f'}};\nstatic_assert(sizeof(AppleUSBXHCI)=={xhci_abi["instance_size"]},"Original controller instance size");\n'
(USB_OUT / 'OriginalUsbXhciABI.h').write_text(xhci_header)
require(all(fixture['kernelcache_sha256'] == abi['kernelcache_sha256'] and
            int(fixture['collection_slide'], 16) == slide for fixture in (usb_abi, xhci_abi)),
        'USB ABI fixtures must match the 24A446 display fileset and slide')
usb_flags = ('-I', str(USB_OUT), '-I', str(USB), '-I', str(KITS), '-I', str(remoteproc))
compile_cpp(USB / 'QcomDwc3.cpp', USB_OUT / 'QcomDwc3.o', *usb_flags)
compile_cpp(KITS / 'UsbProbe.cpp', USB_OUT / 'UsbProbe.o', *usb_flags)
usb_raw = (USB_OUT / 'QcomDwc3.o').read_bytes()
usb_found = object_symbols(usb_raw)
usb_bindings = {n: int(v, 16) + slide for n, v in usb_abi['bindings'].items()}
usb_vt = '__ZTV12QcomDwc3Xdci'
usb_entries = object_vtable(usb_raw, usb_found, usb_vt, len(usb_slots))
require(all(usb_entries), f'{usb_vt}: at least the {len(usb_slots)} AppleUSBXDCI entries')
for i, (name, word) in enumerate(usb_entries):
    require(word >> 63 and word >> 48 & 1 and word >> 49 & 3 == 0 and (word >> 32) & 0xffff == usb_slots[i][1],
            f'{usb_vt} slot {i} ({name}) signed with the original diversity {usb_slots[i][1]:#x}')
    if '12AppleUSBXDCI' in name:
        require(i not in usb_pure, f'{usb_vt} slot {i} ({name}) implements an abstract original slot')
        require(usb_bindings.setdefault(name, usb_slots[i][0] + slide) == usb_slots[i][0] + slide, f'{name}: one original address')
    elif not name.startswith(('__ZN12QcomDwc3Xdci', '__ZNK12QcomDwc3Xdci')):
        require(i < usb_abi.get('base_slots', 168), f'{usb_vt} slot {i} ({name}) is inherited from IOService')
usb_slot_by_diversity = {d: i for i, (_, d) in enumerate(usb_slots)}
for name in sorted({n for n, _, k in usb_found if k == 1 and '12AppleUSBXDCI' in n} - set(usb_bindings)):
    slot = usb_slot_by_diversity.get(discriminator(name[1:]))
    require(slot is not None and slot not in usb_pure, f'{name}: an original concrete AppleUSBXDCI slot')
    usb_bindings[name] = usb_slots[slot][0] + slide
# Every inherited slot must be what the original has: a vtable slot of the base class that the native class leaves to IOService is a bug.
xhci_bindings = {n: int(v, 16) + slide for n, v in xhci_abi['bindings'].items()}
xhci_vt = '__ZTV12QcomDwc3Xhci'
xhci_entries = object_vtable(usb_raw, usb_found, xhci_vt, len(xhci_slots))
require(all(xhci_entries), f'{xhci_vt}: at least the {len(xhci_slots)} AppleUSBXHCI entries')
for i, (name, word) in enumerate(xhci_entries):
    require(word >> 63 and word >> 48 & 1 and word >> 49 & 3 == 0 and (word >> 32) & 0xffff == xhci_slots[i][1],
            f'{xhci_vt} slot {i} ({name}) signed with the original diversity {xhci_slots[i][1]:#x}')
    if '12AppleUSBXHCI' in name:
        require(xhci_bindings.setdefault(name, xhci_slots[i][0] + slide) == xhci_slots[i][0] + slide, f'{name}: one original address')
    elif not name.startswith(('__ZN12QcomDwc3Xhci', '__ZNK12QcomDwc3Xhci')):
        require(i < xhci_abi.get('base_slots', 168), f'{xhci_vt} slot {i} ({name}) is inherited from IOService')
# Targets below the kernel's text are the original's overrides in its kexts.
XHCI_BASE = xhci_abi.get('base_slots', 168)
kernel_text = range(*(int(x, 16) for x in xhci_abi['kernel_text'])) if 'kernel_text' in xhci_abi else range(0xfffffe000b000000, 1 << 64)
xhci_io = {i for i, (t, _) in enumerate(xhci_slots[:XHCI_BASE]) if t not in kernel_text and i not in (0, 1, 7)}
for i in sorted(xhci_io):
    require('12AppleUSBXHCI' in xhci_entries[i][0] or 'QcomDwc3Xhci' in xhci_entries[i][0], f'{xhci_vt} slot {i} ({xhci_entries[i][0]}) reaches the original override')
xhci_slot_by_diversity = {d: i for i, (_, d) in enumerate(xhci_slots)}
for name in sorted({n for n, _, k in usb_found if k == 1 and '12AppleUSBXHCI' in n} - set(xhci_bindings)):
    slot = xhci_slot_by_diversity.get(discriminator(name[1:]))
    require(slot is not None, f'{name}: an original concrete AppleUSBXHCI slot')
    xhci_bindings[name] = xhci_slots[slot][0] + slide
usb_bindings.update(xhci_bindings)
USB_DATA = {'__ZN12AppleUSBXDCI10gMetaClassE', '__ZTV12AppleUSBXDCI', '__ZN12AppleUSBXHCI10gMetaClassE', '__ZTV12AppleUSBXHCI'}
usb_text, usb_addresses = '.text\n.p2align 2\n', ''
for name, va in sorted(usb_bindings.items()):
    if name in USB_DATA:
        usb_addresses += f'.globl {name}\n.set {name}, {va:#x}\n'
    else:
        usb_addresses += f'.globl {name}.original\n.set {name}.original, {va:#x}\n'
        usb_text += f'.globl {name}\n{name}:\n bti c\n b {name}.original\n'
(USB_OUT / 'usb-bindings.S').write_text(usb_text)
(USB_OUT / 'usb-addresses.S').write_text(usb_addresses)
for stem in ('usb-bindings', 'usb-addresses'):
    run(['xcrun', 'clang', '-target', TRIPLE, '-isysroot', sdk, '-c', USB_OUT / (stem + '.S'), '-o', USB_OUT / (stem + '.o')])
usb_late = USB_OUT / 'QcomDwc3.late.o'
run([objcopy, '--remove-section=__DATA,__mod_init_func', '--globalize-symbol=__GLOBAL__sub_I_QcomDwc3.cpp',
     USB_OUT / 'QcomDwc3.o', usb_late])
# veryu USB support: Geni I2C for the WCD USBSS path, QcomRpmh/Glink/Qmp
# protocol cores from the existing Sm7675Platform kit, and the AppsSmmu mutex
# / GCC read-clear-set helper QcomDwc3 expects.
usb_support_objects = [usb_late, USB_OUT / 'usb-bindings.o', USB_OUT / 'usb-addresses.o',
                       USB_OUT / 'UsbProbe.o']
compile_probe(process_record, KITS / 'GeniI2c.c', USB_OUT / 'GeniI2c.o',
              ['-mgeneral-regs-only', '-I', str(KITS)])
usb_support_objects.append(USB_OUT / 'GeniI2c.o')
for stem in ('QcomRpmh', 'QcomGlink', 'QcomQmp', 'QcomMdt', 'QcomSmem', 'QcomQrtr'):
    compile_probe(process_record, remoteproc / (stem + '.c'), USB_OUT / (stem + '.o'),
                  ['-mgeneral-regs-only', '-I', str(remoteproc), '-I', str(KITS)])
    usb_support_objects.append(USB_OUT / (stem + '.o'))
compile_cpp(KITS / 'MuyuUsbSupport.cpp', USB_OUT / 'MuyuUsbSupport.o', '-I', str(KITS))
usb_support_objects.append(USB_OUT / 'MuyuUsbSupport.o')

# Board power and ADSP bring-up. The six Qcom protocol objects above are
# deliberately reused; only the protocol pieces unique to ADSP are compiled
# here. The battery manager, charge auth and battery service are forced into
# read-only mode so this image can publish battery data without changing
# charge limits, thermal policy, FCC, USB input limits or charger auth state.
POWER = KITS
POWER_OUT = OUT / 'muyu-power'
POWER_OUT.mkdir(parents=True, exist_ok=True)
require((POWER / 'ShengBattery.cpp').is_file(), 'Muyu power sources are missing from kits/muyu')
firmware_record = json.loads(
    (ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT/kern_exec.o.json')
    .read_text().strip().rstrip(','))
power_support_objects = []
power_c_sources = (
    ('AdspFirmware.c', firmware_record, ()),
    ('FatVolume.c', process_record, ()),
    ('ShengBattmgr.c', process_record, ('-Oz', '-DMUYU_POWER_READ_ONLY=1')),
    ('ShengChargeAuth.c', process_record, ('-DMUYU_POWER_READ_ONLY=1',)),
    ('ShengQrtr.c', process_record, ('-DMUYU_POWER_READ_ONLY=1',)),
    ('ShengScm.c', process_record, ()),
    ('QcomSmp2p.c', process_record, ()),
)
for name, record, extra in power_c_sources:
    dst = POWER_OUT / (Path(name).stem + '.o')
    compile_probe(record, POWER / name, dst,
                  ['-mgeneral-regs-only', '-I', str(POWER), *extra])
    power_support_objects.append(dst)
adsp_probe = POWER_OUT / 'AdspProbe.o'
compile_cpp(POWER / 'AdspProbe.cpp', adsp_probe, '-I', str(POWER))
battery_probe = POWER_OUT / 'BatteryProbe.o'
compile_cpp(POWER / 'BatteryProbe.cpp', battery_probe, '-DMUYU_BATTERY_BUILTIN=1', '-I', str(POWER))
power_support_objects.extend((adsp_probe, battery_probe))
battery_obj = POWER_OUT / 'ShengBattery.o'
compile_cpp(POWER / 'ShengBattery.cpp', battery_obj, '-Oz', '-DMUYU_POWER_READ_ONLY=1',
            '-I', str(POWER))
battery_late = POWER_OUT / 'ShengBattery.late.o'
run([objcopy, '--remove-section=__DATA,__mod_init_func',
     '--globalize-symbol=__GLOBAL__sub_I_ShengBattery.cpp', battery_obj, battery_late])
power_support_objects.append(battery_late)



archive = OUT / 'libNativeLegacyDisplay.late.a'
archive.unlink(missing_ok=True)
run(['xcrun', 'ar', 'rcs', archive, late, OUT / 'original-bindings.o', OUT / 'original-addresses.o',
     OUT / 'LegacyDisplayProbe.o', OUT / 'LegacyDisplaySupport27.o', gop_late, *process_objects, s0_object, buttons_late, *hid_objects, *touch_objects, backlight_late, backlight_probe_obj,
     wake_buttons_obj, sleep_obj, sleep_stubs_obj])
run(['xcrun', 'ar', 'rcs', archive, gpu_power_obj, gpu_memory_pool_obj, display_stubs_obj, boot_latency_stub_obj, keystore_obj, keyevents_late, thermal_probe_obj, cpufreq_obj, *usb_support_objects])
run(['xcrun', 'ar', 'rcs', archive, *power_support_objects])
for obj_path in (late, OUT / 'LegacyDisplayProbe.o', OUT / 'LegacyDisplaySupport27.o', gop_late, *process_objects, s0_object, buttons_late, *touch_objects, backlight_late, backlight_probe_obj, wake_buttons_obj, sleep_obj, sleep_stubs_obj, gpu_power_obj, gpu_memory_pool_obj, display_stubs_obj, boot_latency_stub_obj, keystore_obj, keyevents_late, thermal_probe_obj, cpufreq_obj, *usb_support_objects, *power_support_objects):
    check_object(obj_path.read_bytes(), obj_path.name)
sources = [p for p in (ROOT / 'drivers/GopFramebuffer').iterdir() if p.suffix in ('.h', '.cpp')]
sources.append(staged_source)
sources.extend((source, support, ABI_PATH, Path(__file__).resolve(), ROOT / 'scripts/build-arm-driver.py',
                ROOT / STAGING_HELPER))
sources.extend((source.with_name('BootProgressCore.h'), source.with_name('BootProgressDisplay.h'), ROOT / 'scripts/Font.h'))
sources.extend((*process_sources, source.with_name('BootUiTraceCore.h'), source.with_name('BootUiTraceDetails.h')))
sources.extend(source.with_name(name) for name in ('SmpS0Probe.c', 'SmpS0Probe.h'))
sources.extend((buttons_source, buttons_source.with_name('Buttons27Core.h'), buttons_source.with_name('BootResetCore.h'),
                hid_fixture, observer_fixture, backlight_source, source.with_name('BacklightProbe.cpp'),
                source.with_name('UkeBacklightState.h'), source.with_name('UkeClassRegistration.h'), source.with_name('UkeUsbBoard.h'),
                source.with_name('UkeSleep.cpp'), source.with_name('MuyuSleepStubs.cpp'),
                source.with_name('ButtonProbeMuyu.cpp'), source.with_name('UkeButtonState.h')))
sources.extend((ROOT / 'kits/muyu/KeyStoreProbe.cpp', ROOT / 'drivers/AppleKeyStoreState/NativeKeyStoreEvents.cpp', ROOT / 'kits/muyu/GpuPowerProbe.cpp', ROOT / 'kits/muyu/GpuMemoryPool.cpp', ROOT / 'kits/muyu/GpuDcvsOpps.h', ROOT / 'kits/muyu/GpuPowerBoard.h',
                ROOT / 'kits/muyu/MuyuBootLatencyStub.c', ROOT / 'kits/muyu/BootLatencyTrace.h', ROOT / 'kits/muyu/MuyuThermalProbe.c', ROOT / 'kits/muyu/MuyuThermal.h', ROOT / 'kits/muyu/CpuFreqProbe.cpp',
                ROOT / 'kits/muyu/LegacyDisplayStubs.c'))
sources.extend((*touch_c, nvt_dir / 'NativeNovatekTouch.cpp', nvt_dir / 'NativeNovatekTouch.h',
                nvt_dir / 'NvtProtocol.h', nvt_dir / 'NvtTouchCore.h', geni_dir / 'GeniSpi.h',
                *(source.with_name(name) for name in ('Touch27Report.h', 'Touch27Latency.h', 'TouchBoardMuyu.h', 'SmmuBypass.h'))))
sources.extend([USB / name for name in ('QcomDwc3.cpp', 'QcomEusb2Phy.h', 'QcomQmpUsb3.h', 'MuyuQmpUsb3.h', 'QcomUcsi.h')])
sources.extend([ROOT / 'scripts' / f'usb-{kind}-24A446.json' for kind in ('xdci', 'xhci')])
sources.extend([KITS / 'UsbProbe.cpp', KITS / 'GeniI2c.c', KITS / 'GeniI2c.h', KITS / 'MuyuUsbSupport.cpp'])
sources.extend(remoteproc / (stem + '.c') for stem in ('QcomRpmh', 'QcomGlink', 'QcomQmp', 'QcomMdt', 'QcomSmem', 'QcomQrtr'))
power_source_names = ('AdspFirmware.c', 'AdspProbe.cpp', 'BatteryProbe.cpp', 'FatVolume.c', 'FatVolume.h',
                      'QcomSmp2p.c', 'QcomSmp2p.h', 'ShengAdsp.h', 'ShengBattery.cpp', 'ShengBattmgr.c',
                      'ShengBattmgr.h', 'ShengChargeAuth.c', 'ShengChargeAuth.h', 'ShengChargeThermal.h',
                      'ShengPowerPolicy.h', 'ShengQrtr.c', 'ShengScm.c', 'ShengScm.h')
sources.extend(POWER / name for name in power_source_names)
(OUT / 'build-report.json').write_text(json.dumps(dict(
    source_sha256={str(p.relative_to(ROOT)): sha(p) for p in sorted(sources)},
    gop_touch_trace=dict(revision=GOP_REVISION, source=GOP_SOURCE.as_posix(), source_sha256=gop_source_hash,
                         staged_source=STAGED_SOURCE.as_posix(), staged_sha256=staged_gop_hash,
                         helper_sha256=sha(ROOT / STAGING_HELPER)),
    gop_revision=GOP_REVISION, generated_abi_sha256=sha(OUT / 'OriginalLegacyFramebufferABI.h'),
    kernelcache_sha256=abi['kernelcache_sha256'], compiled_object_sha256=sha(obj), archive_sha256=sha(archive),
    bindings={n: hex(v) for n, v in bindings.items()}, virtual_entries=len(slots), owned_entries=owned,
    inherited_native_entries=native, original_bindings='fixed-collection-addresses', original_instructions_modified=False,
    muyu_buttons27=hid_report, muyu_touch27=dict(firmware_sha256=FIRMWARE_SHA256,
        firmware_bytes=FIRMWARE_BYTES, transport='geni-se4-poll', hid='keyboard-digitizer',
        sampling='native-point-table', event_service='integrated-touchscreen',
        primary_usage='digitizer-first', observer='native-event-client',
        delivery='backboard-queue-snapshot', liveness='point-and-hid-progress',
        latency='windowed-stage-histograms', swap_timing='request-paired-copy-retire-timeout',
        touch_request_trace=TOUCH_REQUEST_TRACE),
    muyu_power=dict(read_only=True, macro='MUYU_POWER_READ_ONLY=1',
                    objects={p.name: sha(p) for p in power_support_objects},
                    sources=list(power_source_names))), indent=2) + '\n')
print(f'GopFramebuffer: validated {len(slots)} arm64e virtual entries, {len(owned)} owned, '
      f'{len(native)} native, {len(bindings)} original bindings')
