#!/usr/bin/env python3
"""Prepare a probe-disabled control from the verified S0 observation image."""
import argparse
import json
from pathlib import Path
import runpy


S0 = runpy.run_path(str(Path(__file__).resolve().with_name('prepare-muyu-s0-observe.py')))
SOURCE_BOOT = 'smp-s0-observe-24A446.img'
SOURCE_SHA = 'ddbf79fa6eca5f7759790042bfca2d615ff9189ec6b14ebff28848f76e90668a'
OUTPUT_BOOT = 'smp-s0-disabled-24A446.img'
ENABLED = S0['ARG']
DISABLED = 'muyu-s0-diag=0'


def disabled_menu(menu):
    suffix = f' {ENABLED}"'.encode('ascii')
    if menu.count(suffix) != 1:
        raise ValueError('Expected one S0 switch at the end of the default arguments')
    original = menu.replace(suffix, b'"', 1)
    if S0['s0_menu'](original)[0] != menu:
        raise ValueError('The S0 switch is not on the verified default entry')
    offset = menu.index(suffix) + len(suffix) - 2
    return menu[:offset] + b'0' + menu[offset + 1:], offset


def require_only_flag_change(before, after, offset):
    old, new = memoryview(before), memoryview(after)
    if (len(old) != len(new) or not 0 <= offset < len(old) or
            old[offset] != ord('1') or new[offset] != ord('0') or
            old[:offset] != new[:offset] or old[offset + 1:] != new[offset + 1:]):
        raise ValueError('Expected exactly one payload byte to change, from 1 to 0')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('candidate', type=Path, help='Verified S0 observation directory')
    parser.add_argument('output', type=Path, help='New output directory')
    args = parser.parse_args()
    display = S0['load']('prepare-muyu-display-v0.py')
    fat_type = S0['load']('prepare-m5-entry-probe.py')['Fat32']
    sha = display['sha']
    boot = (args.candidate / SOURCE_BOOT).read_bytes()
    if sha(boot) != SOURCE_SHA:
        raise ValueError('Expected the verified S0 observation image')
    fat = fat_type(args.candidate / 'payload.img')
    original = bytes(fat.data)
    if not original or not boot.endswith(original):
        raise ValueError('Expected the byte-identical S0 payload')
    config, kernel = display['CONFIG'], display['KERNEL']
    menu, offset = disabled_menu(fat.read_file(config))
    chain = fat.chain(fat.find(config)['cluster'])
    index, within = divmod(offset, fat.cluster_bytes)
    offset = fat.cluster_offset(chain[index]) + within
    fat.write_file(config, menu)
    require_only_flag_change(original, fat.data, offset)
    payload = bytes(fat.data)
    kernel_sha = sha(fat.read_file(kernel))
    if json.loads(fat.read_file(display['HMAC_FILE']))['kernel_sha256'] != kernel_sha:
        raise ValueError('POST metadata does not match the packaged kernel')

    args.output.mkdir(exist_ok=False)
    payload_path = args.output / 'payload.img'
    with payload_path.open('xb') as stream:
        stream.write(payload)
    checked = fat_type(payload_path)
    require_only_flag_change(original, checked.data, offset)
    if checked.read_file(config) != menu:
        raise ValueError('Disabled S0 menu did not round-trip')
    image = args.output / OUTPUT_BOOT
    report = display['compose'](boot, original, payload, image)
    packed = image.read_bytes()
    start = len(boot) - len(original)
    if (len(packed) != len(boot) or packed[:576] != boot[:576] or
            packed[596:start] != boot[596:start] or packed[start:] != payload or
            report['uefi_kernel_sha256'] != S0['UEFI_SHA']):
        raise ValueError('Unexpected change outside the v0 image ID and the menu flag')
    report.update(source_boot_sha256=SOURCE_SHA, payload_sha256=sha(payload),
                  kernel_sha256=kernel_sha, menu_sha256=sha(menu),
                  previous_argument=ENABLED, control_argument=DISABLED,
                  changed_payload_bytes=1, status='offline-pass', device_tested=False)
    text = json.dumps(report, indent=2) + '\n'
    with (args.output / 'comparison.json').open('x', encoding='utf-8') as stream:
        stream.write(text)
    print(text, end='')


if __name__ == '__main__':
    main()
