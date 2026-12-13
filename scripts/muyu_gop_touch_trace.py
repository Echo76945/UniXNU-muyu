# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Stage observation-only hooks on the reviewed 24A446 Muyu GOP backend."""
import hashlib
from pathlib import Path

GOP_REVISION = 'f3e29a2401cf1242b4e2eaf2b89ef2dd2fcacbaa'
# The CI --local-module checkout, not the older copy in the device repository.
GOP_SOURCE = Path('drivers/GopFramebuffer/NativeLegacyDisplay.cpp')
GOP_SOURCE_SHA256 = '14a73597f2aa61fa6abf5eb4210cfb8960eadf80ca612ba1ab930f99d432c9d4'
STAGED_SOURCE_SHA256 = 'ead13f76c4db2faae227c5c153390da0034e99c229b9babb8d8aad83b1fd8af3'
TOUCH_REQUEST_TRACE = 'uncorrelated-input-and-request-stages'
STAGED_SOURCE = Path('build/native-legacy-display/touch-trace/NativeLegacyDisplay.cpp')
STAGING_HELPER = Path('scripts/muyu_gop_touch_trace.py')
BEGIN_COPY = 'muyu_touch27_latency_copy_stage(request, false);'
END_COPY = 'muyu_touch27_latency_copy_stage(request, true);'
STORE_BARRIER = '__asm__ volatile("dsb sy" ::: "memory");'


def instrument_gop_source(source: bytes) -> bytes:
    if hashlib.sha256(source).hexdigest() != GOP_SOURCE_SHA256:
        raise ValueError(f'24A446 Muyu GOP touch tracing requires the exact reviewed GOP checkout {GOP_REVISION}')

    text = source.decode('utf-8')

    def replace(old, new):
        nonlocal text
        if text.count(old) != 1:
            raise ValueError(f'24A446 GOP touch trace anchor is missing or ambiguous: {old!r}')
        text = text.replace(old, new, 1)

    abi_header = '#include "OriginalLegacyFramebufferABI.h"\n'
    replace(abi_header, abi_header + '#include "Touch27Latency.h"\n')
    validate = '    bool validateSwap(const OriginalLegacySwapRequest *request) override {\n'
    replace(validate, validate + '        muyu_touch27_latency_validate_begin(request);\n')
    selected = ('        const OriginalLegacySwapRequest *request=pendingSwapRequest();\n'
                '        if(!request || !isValidated(request)){stat(4);return;}\n')
    replace(selected, selected + '        muyu_touch27_latency_selected(request);\n')

    blank = '            if(!native_legacy_fill_pixels(reinterpret_cast<volatile void *>(bootMapping->getVirtualAddress()),\n'
    replace(blank, f'            {BEGIN_COPY}\n' + blank)
    blank_done = f'            {STORE_BARRIER}\n            shadowValid=false;'
    replace(blank_done, f'            {STORE_BARRIER}\n            {END_COPY}\n            shadowValid=false;')

    half = '            if(!convertHalfRows(reinterpret_cast<volatile void *>(bootMapping->getVirtualAddress()),bootMapping->getLength(),video.v_rowBytes,\n'
    replace(half, f'            {BEGIN_COPY}\n' + half)

    # A differential attempt and its plain fallback are one request copy phase.
    regular = '        uint64_t stored=UINT64_MAX;\n'
    replace(regular, regular + '        bool touchCopyStarted=false;\n')
    diff = '            if(!diffOff && shadow && shadowBytes>=need)\n'
    replace(diff, diff.rstrip('\n') + f' {{\n                {BEGIN_COPY}\n                touchCopyStarted=true;\n')
    diff_done = '                    source->getLength(),sourceStride,width,height,shadow,shadowValid);\n'
    replace(diff_done, diff_done + '            }\n')
    plain = '        if(stored==UINT64_MAX) {\n            shadowValid=false;\n'
    replace(plain, plain + f'            if(!touchCopyStarted) {BEGIN_COPY}\n')
    # Keep the existing hardware-counter sample bounded by its original reads.
    for indent, byte_count in ((12, 'length'), (8, 'stored')):
        timing = f'native_legacy_copy_timing_observed(copyEnd-copyStart,{byte_count});}}\n'
        counter = '{uint64_t copyEnd;__asm__ volatile("isb\\n\\tmrs %0, cntpct_el0":"=r"(copyEnd));'
        original_end = f'{" " * indent}{STORE_BARRIER}\n{" " * indent}{counter}{timing}'
        replace(original_end, f'{" " * indent}{STORE_BARRIER}\n{" " * indent}{counter}\n'
                f'{" " * (indent + 4)}{END_COPY}\n{" " * (indent + 4)}{timing}')

    dequeued = '        if(!activateOnlyPendingSwap(request))return false;\n'
    replace(dequeued, dequeued + '        const uint64_t touchRetireId=muyu_touch27_latency_retiring(request);\n')
    complete = '        IOMobileFramebufferLegacy::completeCurrentSwap();\n'
    replace(complete, complete + '        muyu_touch27_latency_retire_end(touchRetireId);\n')
    return text.encode('utf-8')


def stage_gop_source(source: Path, build_root: Path) -> tuple[Path, str, str]:
    original = source.read_bytes()
    staged = instrument_gop_source(original)
    staged_hash = hashlib.sha256(staged).hexdigest()
    if staged_hash != STAGED_SOURCE_SHA256:
        raise ValueError('The staged GOP source differs from the reviewed observation patch')
    destination = Path(build_root) / STAGED_SOURCE
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(staged)
    return destination, GOP_SOURCE_SHA256, staged_hash
