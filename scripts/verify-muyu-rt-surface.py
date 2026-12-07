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
    dram, size = 0x80000000, 0x10000000

    def run(wimg, physical):
        cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        pages = {stack, stop, counter & ~4095, addr['_gDramBase'] & ~4095, addr['_gDramSize'] & ~4095}
        pages.update(range(start & ~4095, (end + 4095) & ~4095, 4096))
        for page in pages:
            cpu.mem_map(page, 4096)
        cpu.mem_write(start, kernel.read(start, end - start))
        # Skip the out-of-range diagnostic counter only; keep both pmap return paths intact.
        cpu.mem_write(counter, bytes.fromhex('c0035fd6'))  # ret
        cpu.mem_write(addr['_gDramBase'], struct.pack('<Q', dram))
        cpu.mem_write(addr['_gDramSize'], struct.pack('<Q', size))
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
    return {name: run(*args) for name, args in tests.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=Path)
    parser.add_argument('candidate', type=Path)
    args = parser.parse_args()
    baseline, candidate = probe(args.baseline), probe(args.candidate)
    normal_nc, device = 1 << 2, 7 << 2  # non-XS MAIR attributes on the pinned BCM2837 target
    attribute_mask = 7 << 2
    if baseline['rt_dram'] & attribute_mask != device or baseline['writecombine_dram'] & attribute_mask != normal_nc:
        raise SystemExit('Baseline does not have the reviewed Device and Normal memory classes')
    expected = dict(baseline, rt_dram=(baseline['rt_dram'] & ~attribute_mask) | normal_nc)
    print(json.dumps({label: {name: hex(pte) for name, pte in result.items()}
                      for label, result in (('baseline', baseline), ('candidate', candidate))}, indent=2), flush=True)
    if candidate != expected:
        raise SystemExit('Expected only the real-time DRAM attribute to change from Device to Normal Non-cacheable')


if __name__ == '__main__':
    main()
