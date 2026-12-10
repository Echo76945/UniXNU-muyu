#!/usr/bin/env python3
"""Check the 24A446 input experiment against the observed lock-screen boot."""
import argparse
import json
from pathlib import Path
import runpy
import struct
import tomllib

SCRIPTS = Path(__file__).resolve().parent
LOCKSCREEN_SHA256 = '5783de9d8a294ced19473dab4b20b7fb156373fdd620396cb40c9992c7727467'
BOOT = 'muyu-m5-24A446-gop-v0.img'


def inputs(directory, layout, fat_type):
    boot = (directory / BOOT).read_bytes()
    payload = fat_type(directory / 'payload.img')
    report = json.loads((directory / 'comparison.json').read_bytes())
    if (boot[:8] != b'ANDROID!' or report['status'] != 'offline-pass'
            or report['boot_sha256'] != layout['sha'](boot)
            or report['payload_sha256'] != layout['sha'](payload.data)):
        raise ValueError(f'{directory}: files do not match the verified report')
    kernel_size, _, payload_size = struct.unpack_from('<3I', boot, 8)
    start = layout['PAGE'] + layout['align'](kernel_size, layout['PAGE'])
    if payload_size != len(payload.data) or boot[start:] != payload.data:
        raise ValueError(f'{directory}: boot image does not contain the verified FAT payload')
    # Ignore the payload size and recomputed boot ID when comparing envelopes.
    header = bytearray(boot[:start])
    header[16:20] = bytes(4)
    header[576:596] = bytes(20)
    config = tomllib.loads(payload.read_file(layout['CONFIG']).decode('utf-8'))
    return report, payload, header, config


def compare(lockscreen, candidate, *, touch=False, no_home_button=False):
    if no_home_button and not touch:
        raise ValueError('The no-Home-button profile requires the touchscreen candidate')
    layout = runpy.run_path(str(SCRIPTS / 'prepare-muyu-display-v0.py'))
    fat_type = runpy.run_path(str(SCRIPTS / 'prepare-m5-entry-probe.py'))['Fat32']
    old, base_fat, base_header, expected = inputs(lockscreen, layout, fat_type)
    new, test_fat, test_header, actual = inputs(candidate, layout, fat_type)
    if old['boot_sha256'] != LOCKSCREEN_SHA256 or base_header != test_header:
        raise ValueError('The test must retain the observed lock-screen UEFI and boot envelope')
    for name in layout['SIDECARS']:
        original = base_fat.read_file(name)
        if no_home_button and name == layout['KERNEL'] + '.adt':
            original = layout['with_no_home_button'](original)
        if original != test_fat.read_file(name):
            raise ValueError(f'Unexpected difference in {name}')
    entry, = [item for item in expected['entry'] if item['id'] == 'xnu-console']
    entry['args'] += ' ' + ('muyu-touch-drv=1' if touch else 'muyu-buttons=1')
    entry['title'] = ('Muyu 24A446 Novatek touch test' if touch else
                      'Muyu 24A446 input diagnostics (Power / Vol Down)')
    if actual != expected:
        raise ValueError('Unexpected changes outside the input flag and diagnostic title')
    kernel = test_fat.read_file(layout['KERNEL'])
    marker = b'muyu-touch-drv\0' if touch else b'muyu-buttons\0'
    if marker not in kernel or kernel == base_fat.read_file(layout['KERNEL']):
        raise ValueError('The test must have a new input kernel')
    return {'status': 'offline-pass', 'lockscreen_sha256': old['boot_sha256'],
            'test_sha256': new['boot_sha256'], 'packaged_kernel_sha256': layout['sha'](kernel),
            'console_args_bytes': len(entry['args'].encode('utf-8'))}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('lockscreen', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--touch', action='store_true', help='Compare the Novatek touch test entry')
    parser.add_argument('--no-home-button', action='store_true', help='Allow the reviewed Muyu buttons node')
    args = parser.parse_args()
    try:
        print(json.dumps(compare(args.lockscreen, args.candidate, touch=args.touch,
                                 no_home_button=args.no_home_button), indent=2))
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
