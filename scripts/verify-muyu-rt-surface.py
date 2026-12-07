#!/usr/bin/env python3
"""Check the linked pmap's real-time DRAM/Device selection on the 24A446 port."""

import argparse
import json
from pathlib import Path
import struct

from kc_image import Image
from unicorn import UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM, Uc
from unicorn.arm64_const import UC_ARM64_REG_SP, UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X30


def probe(path):
    data = path.read_bytes()
    collection = Image(data)
    kernel = Image(data, collection.entries['com.apple.kernel'][1])
    symbols = kernel.symbols()
    addr = {name: va for va, names in symbols.items() for name in names}
    start = addr['_wimg_to_pte']
    end = min(va for va in symbols if va > start and kernel.section(va) == kernel.section(start))
    counter = addr['_pmap_wcrt_on_non_dram_count_increment_atomic']
    if start <= counter < end:
        raise ValueError('Unexpected overlap of the pmap function and diagnostic counter')
    stack, stop = 0x200000, 0x100000
    dram, size = 0x80000000, 0x80000000
    managed_start, managed_end = 0xc0000000, 0x1f0000000
    bounds = {'_gDramBase': dram, '_gDramSize': size,
              '_vm_first_phys': managed_start, '_vm_last_phys': managed_end}

    def run(wimg, physical):
        cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        pages = {stack, stop, counter & ~4095, *(addr[name] & ~4095 for name in bounds)}
        pages.update(range(start & ~4095, (end + 4095) & ~4095, 4096))
        for page in pages:
            cpu.mem_map(page, 4096)
        cpu.mem_write(start, kernel.read(start, end - start))
        # Skip the out-of-range diagnostic counter only; keep both pmap return paths intact.
        cpu.mem_write(counter, bytes.fromhex('c0035fd6'))  # ret
        for name, value in bounds.items():
            cpu.mem_write(addr[name], struct.pack('<Q', value))
        reached_return = False

        def watch(uc, pc, length, _):
            nonlocal reached_return
            if not start <= pc < end and pc != counter:
                raise ValueError(f'Unexpected branch outside pmap probe: {pc:#x}')
            if length == 4 and uc.mem_read(pc, 4) == bytes.fromhex('ff0f5fd6'):  # retab
                reached_return = True
                uc.emu_stop()

        cpu.hook_add(UC_HOOK_CODE, watch)
        for reg, value in ((UC_ARM64_REG_X0, wimg), (UC_ARM64_REG_X1, physical),
                           (UC_ARM64_REG_SP, stack + 4096), (UC_ARM64_REG_X30, stop)):
            cpu.reg_write(reg, value)
        cpu.emu_start(start, stop, count=256)
        if not reached_return:
            raise ValueError('No valid pmap return in emulator')
        return cpu.reg_read(UC_ARM64_REG_X0)

    tests = {'rt_dram': (0x17, dram), 'rt_outside_dram': (0x17, dram + size),
             'writecombine_dram': (6, dram), 'writecombine_outside_dram': (6, dram + size),
             'io_dram': (7, dram), 'io_outside_dram': (7, dram + size)}
    # Quirks of the native target must not turn non-RAM into Normal memory.
    for mode, wimg in (('rt', 0x17), ('writecombine', 6), ('io', 7)):
        tests[f'{mode}_mmio_below'] = wimg, dram - 4096
        tests[f'{mode}_last_managed'] = wimg, managed_end - 4096
        tests[f'{mode}_mmio_above'] = wimg, managed_end
    return {name: run(*args) for name, args in tests.items()}


def verify(baseline, candidate, *, managed_ranges=False):
    normal_nc, device = 1 << 2, 7 << 2  # non-XS MAIR attributes on the pinned BCM2837 target
    attribute_mask = 7 << 2
    changed = ('rt_outside_dram', 'rt_last_managed', 'writecombine_outside_dram', 'writecombine_last_managed') \
        if managed_ranges else ('rt_dram',)
    if any(baseline[name] & attribute_mask != device for name in changed) or \
            baseline['writecombine_dram'] & attribute_mask != normal_nc or \
            (managed_ranges and baseline['rt_dram'] & attribute_mask != normal_nc):
        raise ValueError('Baseline does not have the reviewed Device and Normal memory classes')
    expected = dict(baseline)
    for name in changed:
        expected[name] = (baseline[name] & ~attribute_mask) | normal_nc
    if candidate != expected:
        wrong = ', '.join(name for name, value in expected.items() if candidate.get(name) != value)
        raise ValueError(f'Unexpected pmap result: {wrong}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--managed-ranges', action='store_true',
                        help='Compare the managed-range fix against the first RT attribute fix')
    args = parser.parse_args()
    baseline, candidate = probe(args.baseline), probe(args.candidate)
    print(json.dumps({label: {name: hex(pte) for name, pte in result.items()}
                      for label, result in (('baseline', baseline), ('candidate', candidate))}, indent=2), flush=True)
    try:
        verify(baseline, candidate, managed_ranges=args.managed_ranges)
    except ValueError as error:
        raise SystemExit(str(error)) from None


if __name__ == '__main__':
    main()
