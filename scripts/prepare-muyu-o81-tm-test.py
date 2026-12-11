#!/usr/bin/env python3
"""Package an O81 Tianma test from a verified 24A446 boot or kernel build."""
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
QUIET_BOOT = '6245997760e88e487915973bbff52cd9876a2f279b4bb215f3045fb25a1314ee'
QUIET_KERNEL = 'd3d73c693f1676ff78c51b86dc8a97ccfde75eede5a8b72dbe5cacdcd8bcff36'
TM_FIRMWARE = '24aea6aef2970b641ec716522cebdc81500594cb53574b6c3587b2f061913084'
LATENCY_ARG = 'muyu-touch-latency=1'


def latency_menu(raw):
    menu = tomllib.loads(raw.decode())
    default, = [entry for entry in menu['entry'] if entry['id'] == menu['boot']['default']]
    flags = default['args']
    tokens = flags.split()
    if (default['id'] != 'xnu-console' or 'muyu-touch-drv=1' not in tokens
            or any(token.startswith(('muyu-logo-status=', 'muyu-touch-latency=')) for token in tokens)):
        raise ValueError('Latency diagnostics require the quiet Tianma touch entry')
    updated_flags = flags + ' ' + LATENCY_ARG
    if len(updated_flags.encode()) > 1000:
        raise ValueError('Latency boot arguments exceed the 1000-byte limit')
    line = ('args = ' + json.dumps(flags)).encode()
    if raw.count(line) != 1:
        raise ValueError('Expected one unambiguous default boot argument assignment')
    updated = raw.replace(line, ('args = ' + json.dumps(updated_flags)).encode(), 1)
    default['args'] = updated_flags
    if tomllib.loads(updated.decode()) != menu:
        raise ValueError('Unexpected changes to the boot menu')
    return updated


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
    parser.add_argument('--verified-work', type=Path,
                        help='Use the verified CI kernel with the quiet Tianma boot as the template')
    parser.add_argument('--touch-latency', action='store_true',
                        help='Enable stage telemetry in a verified latency-capable CI kernel')
    args = parser.parse_args()
    if args.touch_latency and not args.verified_work:
        parser.error('--touch-latency requires --verified-work')
    display = runpy.run_path(str(SCRIPTS / 'prepare-muyu-display-v0.py'))
    entry = runpy.run_path(str(SCRIPTS / 'prepare-m5-entry-probe.py'))
    sha = display['sha']
    boot = (args.baseline / BOOT).read_bytes()
    firmware = args.firmware.read_bytes()
    baseline_boot = QUIET_BOOT if args.verified_work else BASE_BOOT
    baseline_kernel = QUIET_KERNEL if args.verified_work else BASE_KERNEL
    if sha(boot) != baseline_boot or len(firmware) != FIRMWARE_BYTES or sha(firmware) != TM_FIRMWARE:
        raise ValueError('Expected the pinned 24A446 boot and O81 Tianma firmware')

    fat = entry['Fat32'](args.baseline / 'payload.img')
    original = bytes(fat.data)
    kernel_path, seal_path = display['KERNEL'], display['HMAC_FILE']
    original_kernel = fat.read_file(kernel_path)
    original_seal = fat.read_file(seal_path)
    if sha(original_kernel) != baseline_kernel or json.loads(original_seal)['kernel_sha256'] != baseline_kernel:
        raise ValueError('Expected the verified touchscreen liveness kernel')
    kernel = original_kernel
    if args.verified_work:
        verify = runpy.run_path(str(SCRIPTS / 'verify-muyu-logo-kernel.py'))['verify']
        source = args.verified_work / 'kernel'
        linked = source / 'kernel.macho'
        report = verify(linked, json.loads((source / 'kernel.json').read_bytes()),
                        json.loads((source / 'gop-build-report.json').read_bytes()))
        exported = json.loads((source / 'muyu-logo-verification.json').read_bytes())
        if ('muyu_touch27' not in report or any(exported.get(key) != value for key, value in report.items())):
            raise ValueError('Verified CI report does not match the linked touchscreen kernel')
        if args.touch_latency and report['muyu_touch27'].get('latency') != 'windowed-stage-histograms':
            raise ValueError('The linked kernel does not support latency diagnostics')
        kernel = linked.read_bytes()
        if sha(kernel) != report['kernel_sha256']:
            raise ValueError('The linked kernel changed after verification')
    start = firmware_offset(kernel, FIRMWARE_SHA256, sha)
    end = start + FIRMWARE_BYTES
    config = display['CONFIG']
    original_menu = fat.read_file(config)
    packed_menu = latency_menu(original_menu) if args.touch_latency else original_menu
    menu = tomllib.loads(packed_menu.decode())
    console, = [item for item in menu['entry'] if item['id'] == menu['boot']['default']]
    with tempfile.TemporaryDirectory() as directory:
        candidate, seal = display['seal'](kernel[:start] + firmware + kernel[end:],
                                          args.seal_script, console['args'], Path(directory))
    if firmware_offset(candidate, TM_FIRMWARE, sha) != start:
        raise ValueError('Unexpected change to the linked firmware location')
    if not args.verified_work and (candidate[:start] != kernel[:start] or candidate[end:] != kernel[end:]):
        raise ValueError('Unexpected change outside the firmware data')

    fat.write_file(kernel_path, candidate)
    fat.write_file(seal_path, seal)
    if args.touch_latency:
        fat.write_file(config, packed_menu)
    payload = bytes(fat.data)
    args.output.mkdir()
    payload_path = args.output / 'payload.img'
    payload_path.write_bytes(payload)
    checked = entry['Fat32'](payload_path)
    if (checked.read_file(kernel_path) != candidate or checked.read_file(seal_path) != seal
            or checked.read_file(config) != packed_menu):
        raise ValueError('Packed kernel, integrity record or boot menu did not round-trip')
    checked.write_file(kernel_path, original_kernel)
    checked.write_file(seal_path, original_seal)
    if args.touch_latency:
        checked.write_file(config, original_menu)
    if checked.data != original:
        raise ValueError('Unexpected FAT change outside the kernel, integrity record and requested boot arguments')
    boot_path = args.output / BOOT
    report = display['compose'](boot, original, payload, boot_path)
    packed = boot_path.read_bytes()
    ramdisk = len(boot) - len(original)
    if (packed[:576] != boot[:576] or packed[596:ramdisk] != boot[596:ramdisk]
            or packed[ramdisk:] != payload):
        raise ValueError('Unexpected boot change outside the image ID and payload')
    report.update(baseline_boot_sha256=baseline_boot, linked_kernel_sha256=sha(kernel), kernel_sha256=sha(candidate),
                  payload_sha256=sha(payload), firmware_sha256=TM_FIRMWARE,
                  firmware_file_offset=hex(start), firmware_bytes=len(firmware))
    if args.touch_latency:
        report.update(added_argument=LATENCY_ARG, menu_sha256=sha(packed_menu))
    text = json.dumps(report, indent=2) + '\n'
    (args.output / 'comparison.json').write_text(text, encoding='utf-8')
    print(text, end='')


if __name__ == '__main__':
    main()
