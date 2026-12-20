#!/usr/bin/env python3
"""Validate the board profile and all staged firmware before a GPU rebuild."""

import hashlib
import json
from pathlib import Path
import tomllib

from muyu_touch27_input import FIRMWARE_BYTES, TIANMA_SHA256

root = Path(__file__).resolve().parents[1]
board = tomllib.loads((root / 'board.toml').read_text(encoding='utf-8'))
assert int(board['payload']['dram_size'], 0) == 8 << 30
assert board['kernel']['defconfig'] == 'muyu-gpu_defconfig'
args = board['payload']['kernel_args']
assert len(' '.join(args).encode()) <= 1000
for argument in ('muyu-touch-drv=1', 'usb=1', 'sheng-gpu-owned-coherent=1'):
    assert argument in args, argument
pins = dict(board['gpu']['firmware_pins'])
pins = {'muyu-gpu/' + name: pin for name, pin in pins.items()}
pins['novatek/novatek_nt36532_o81_fw_tm.bin'] = {
    'bytes': FIRMWARE_BYTES, 'sha256': TIANMA_SHA256,
}
for name, pin in pins.items():
    data = (root / '.cache/firmware' / name).read_bytes()
    assert len(data) == pin['bytes'], name
    assert hashlib.sha256(data).hexdigest() == pin['sha256'], name
print(json.dumps({'physical_dram_gib': 8, 'firmware_verified': sorted(pins)}))
