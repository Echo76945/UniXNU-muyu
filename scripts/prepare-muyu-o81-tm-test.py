#!/usr/bin/env python3
"""Package a firmware-only O81 Tianma test from the verified 24A446 boot."""
import argparse
import json
from pathlib import Path
import runpy
import struct
import tempfile
import tomllib

from kc_image import Image
from muyu_touch27_input import FIRMWARE_BYTES, FIRMWARE_SHA256


SCRIPTS = Path(__file__).resolve().parent
BOOT = 'muyu-m5-24A446-gop-v0.img'
BASE_BOOT = '7337ccac5f801193628c11f6ada83e3e10d4d0a0a01ec976eabf5b0a89845fa4'
BASE_KERNEL = 'ee1093757a6fb168bd9d374f30762470a527809d49526f899520892f432f988f'
TM_FIRMWARE = '24aea6aef2970b641ec716522cebdc81500594cb53574b6c3587b2f061913084'


def firmware_offset(kernel, expected, sha):
    collection = Image(kernel)
    native = Image(kernel, collection.entries['com.apple.kernel'][1])
    symbols = {name: va for va, names in native.symbols().items() for name in names}
    va = symbols['_native_touch_firmware']
    size, = struct.unpack('<I', collection.read(symbols['_native_touch_firmware_size'], 4))
    if size != FIRMWARE_BYTES or sha(collection.read(va, size)) != expected:
        raise ValueError('Invalid firmware at the linked Novatek data symbol')
    if any(site < va + size and site + 8 > va for site in collection.fixups()):
        raise ValueError('The firmware range overlaps a chained pointer')
    return collection.offset(va, size)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=Path)
    parser.add_argument('firmware', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--seal-script', type=Path, required=True)
    args = parser.parse_args()
    display = runpy.run_path(str(SCRIPTS / 'prepare-muyu-display-v0.py'))
    entry = runpy.run_path(str(SCRIPTS / 'prepare-m5-entry-probe.py'))
    sha = display['sha']
    boot = (args.baseline / BOOT).read_bytes()
    firmware = args.firmware.read_bytes()
    if sha(boot) != BASE_BOOT or len(firmware) != FIRMWARE_BYTES or sha(firmware) != TM_FIRMWARE:
        raise ValueError('Expected the pinned 24A446 boot and O81 Tianma firmware')

    fat = entry['Fat32'](args.baseline / 'payload.img')
    original = bytes(fat.data)
    kernel_path, seal_path = display['KERNEL'], display['HMAC_FILE']
    kernel = fat.read_file(kernel_path)
    original_seal = fat.read_file(seal_path)
    if sha(kernel) != BASE_KERNEL or json.loads(original_seal)['kernel_sha256'] != BASE_KERNEL:
        raise ValueError('Expected the verified touchscreen liveness kernel')
    start = firmware_offset(kernel, FIRMWARE_SHA256, sha)
    end = start + FIRMWARE_BYTES
    menu = tomllib.loads(fat.read_file(display['CONFIG']).decode())
    console, = [item for item in menu['entry'] if item['id'] == menu['boot']['default']]
    with tempfile.TemporaryDirectory() as directory:
        candidate, seal = display['seal'](kernel[:start] + firmware + kernel[end:],
                                          args.seal_script, console['args'], Path(directory))
    if (candidate[:start] != kernel[:start] or candidate[end:] != kernel[end:]
            or firmware_offset(candidate, TM_FIRMWARE, sha) != start):
        raise ValueError('Unexpected change outside the firmware data')

    fat.write_file(kernel_path, candidate)
    fat.write_file(seal_path, seal)
    payload = bytes(fat.data)
    args.output.mkdir()
    payload_path = args.output / 'payload.img'
    payload_path.write_bytes(payload)
    checked = entry['Fat32'](payload_path)
    if checked.read_file(kernel_path) != candidate or checked.read_file(seal_path) != seal:
        raise ValueError('Packed firmware or integrity record did not round-trip')
    checked.write_file(kernel_path, kernel)
    checked.write_file(seal_path, original_seal)
    if checked.data != original:
        raise ValueError('Unexpected FAT change outside the kernel and integrity record')
    boot_path = args.output / BOOT
    report = display['compose'](boot, original, payload, boot_path)
    packed = boot_path.read_bytes()
    ramdisk = len(boot) - len(original)
    if (packed[:576] != boot[:576] or packed[596:ramdisk] != boot[596:ramdisk]
            or packed[ramdisk:] != payload):
        raise ValueError('Unexpected boot change outside the image ID and payload')
    report.update(baseline_boot_sha256=BASE_BOOT, kernel_sha256=sha(candidate),
                  payload_sha256=sha(payload), firmware_sha256=TM_FIRMWARE,
                  firmware_file_offset=hex(start), firmware_bytes=len(firmware))
    text = json.dumps(report, indent=2) + '\n'
    (args.output / 'comparison.json').write_text(text, encoding='utf-8')
    print(text, end='')


if __name__ == '__main__':
    main()
