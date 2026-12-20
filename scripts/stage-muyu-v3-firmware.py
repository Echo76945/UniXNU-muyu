#!/usr/bin/env python3
"""Recover hash-pinned GPU and Tianma build inputs from the verified v3 image."""

import argparse
import hashlib
import json
from pathlib import Path
import runpy
import struct
import tempfile
import tomllib

from kc_image import Image
from muyu_touch27_input import IMAGE_SHA256, KERNEL_SHA256, TIANMA_SHA256, FIRMWARE_BYTES

ROOT = Path(__file__).resolve().parents[1]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('--output', type=Path, default=ROOT / '.cache/firmware')
    args = parser.parse_args()
    image = args.image.read_bytes()
    if digest(image) != IMAGE_SHA256:
        parser.error('Expected the pinned v3 boot image')
    package = runpy.run_path(str(ROOT / 'scripts/package-gm171-m6e.py'))
    with tempfile.TemporaryDirectory() as temporary:
        payload = Path(temporary) / 'payload.img'
        payload.write_bytes(package['split_boot'](image)['payload'])
        fat = package['load']('prepare-m5-entry-probe.py')['Fat32'](payload)
        kernel = fat.read_file(package['KERNEL'])
    if digest(kernel) != KERNEL_SHA256:
        parser.error('Unexpected v3 kernel')
    collection = Image(kernel)
    native = Image(kernel, collection.entries['com.apple.kernel'][1])
    symbols = {name: address for address, names in native.symbols().items() for name in names}
    board = tomllib.loads((ROOT / 'board.toml').read_text(encoding='utf-8'))
    inputs = []
    for name, symbol in (
            ('gen71100_gmu.bin', '_native_adreno_firmware_image'),
            ('gen71100_sqe.fw', '_native_adreno_sqe_firmware_image'),
            ('gen71100_zap.mbn', '_native_adreno_zap_image')):
        pin = board['gpu']['firmware_pins'][name]
        data = collection.read(symbols[symbol], pin['bytes'])
        inputs.append((Path('muyu-gpu') / name, data, pin['sha256']))
    size, = struct.unpack('<I', collection.read(symbols['_native_touch_firmware_size'], 4))
    if size != FIRMWARE_BYTES:
        parser.error('Unexpected embedded touch firmware size')
    inputs.append((Path('novatek/novatek_nt36532_o81_fw_tm.bin'),
                   collection.read(symbols['_native_touch_firmware'], size), TIANMA_SHA256))
    for relative, data, expected in inputs:
        if digest(data) != expected:
            parser.error(f'Embedded firmware hash mismatch for {relative}')
        target = args.output / relative
        if target.exists() and target.read_bytes() != data:
            parser.error(f'Existing build input differs for {relative}')
    report = {'source_image_sha256': IMAGE_SHA256, 'kernel_sha256': KERNEL_SHA256,
              'files': {relative.as_posix(): {'bytes': len(data), 'sha256': digest(data)}
                        for relative, data, _ in inputs}}
    for relative, data, _ in inputs:
        target = args.output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    (args.output / 'v3-firmware-provenance.json').write_text(
        json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
