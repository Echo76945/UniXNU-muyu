#!/usr/bin/env python3
"""Verify the structural identity of an M5 entry-probe boot image."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import struct


ROOT = Path(__file__).resolve().parents[1]


def load_script(name):
    path = ROOT / 'scripts' / name
    spec = importlib.util.spec_from_file_location(path.stem.replace('-', '_'), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def verify_boot_v0(boot, payload):
    transport = load_script('compose-m5-v0-transport.py')
    page = transport.PAGE_SIZE
    if len(boot) < page or boot[:8] != b'ANDROID!':
        raise SystemExit('Missing v0 Android boot header')
    kernel_size = struct.unpack_from('<I', boot, 8)[0]
    expected_header = (
        kernel_size, transport.KERNEL_ADDRESS, len(payload), transport.RAMDISK_ADDRESS,
        0, 0, transport.TAGS_ADDRESS, page, 0, 0,
    )
    if struct.unpack_from('<10I', boot, 8) != expected_header:
        raise SystemExit('Unexpected M5 v0 boot header fields')
    kernel_end = page + kernel_size
    ramdisk_offset = transport.align(kernel_end)
    kernel = boot[page:kernel_end]
    if len(kernel) != transport.EXPECTED_KERNEL_BYTES or sha256(kernel) != transport.EXPECTED_KERNEL_SHA256:
        raise SystemExit('v0 boot kernel does not match the known-good UEFI field')
    if (any(boot[48:576]) or any(boot[596:page]) or any(boot[kernel_end:ramdisk_offset])
            or len(boot) != ramdisk_offset + transport.align(len(payload))):
        raise SystemExit('Unexpected v0 boot padding, text, or length')
    ramdisk_end = ramdisk_offset + len(payload)
    if boot[ramdisk_offset:ramdisk_end] != payload or any(boot[ramdisk_end:]):
        raise SystemExit('v0 boot ramdisk does not round-trip')
    if boot[576:596] != transport.boot_image_id(kernel, payload):
        raise SystemExit('v0 boot image ID does not match the kernel and ramdisk')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--payload', required=True, type=Path)
    parser.add_argument('--boot', required=True, type=Path)
    parser.add_argument('--probe', required=True, choices=('fill', 'reset'))
    parser.add_argument('--reset-delay', type=int, default=6)
    args = parser.parse_args()

    prepare = load_script('prepare-m5-entry-probe.py')
    patch = load_script('patch-xnu-entry-probe.py')
    payload = args.payload.read_bytes()
    boot = args.boot.read_bytes()
    fat = prepare.Fat32(args.payload)
    kernel_name = 'EFI/UniXNU/Payloads/kernel.macho'
    kernel = fat.read_file(kernel_name)
    metadata = json.loads(fat.read_file(kernel_name + '.crypto-hmac.json'))
    if metadata['kernel_sha256'] != sha256(kernel):
        raise SystemExit('Embedded kernel does not match its POST HMAC metadata')

    if boot[:8] != b'ANDROID!':
        raise SystemExit('Boot image has no Android magic')
    kernel_size, ramdisk_size = struct.unpack_from('<II', boot, 8)
    header_size, header_version = struct.unpack_from('<II', boot, 20)[0], struct.unpack_from('<I', boot, 40)[0]
    if header_version == 0:
        verify_boot_v0(boot, payload)
    elif (header_version, header_size) == (4, 1584):
        kernel_offset = prepare.align(header_size, 4096)
        ramdisk_offset = prepare.align(kernel_offset + kernel_size, 4096)
        if boot[ramdisk_offset:ramdisk_offset + ramdisk_size] != payload:
            raise SystemExit('Boot ramdisk is not byte-identical to the payload')
    else:
        raise SystemExit(f'Unexpected boot header v{header_version}/{header_size}')

    data = bytearray(kernel)
    patch.load_segments(data)
    entry = patch.unixthread_pc(data)
    delta = entry - patch.ENTRY_VA
    cave = patch.CAVES[1] + delta
    entry_offset = patch.file_offset(entry)
    entry_word = struct.unpack_from('<I', data, entry_offset)[0]
    branch_delta = entry_word & 0x3FFFFFF
    branch_delta -= 1 << 26 if branch_delta & (1 << 25) else 0
    target = entry + branch_delta * 4
    if entry_word >> 26 != 0b000101 or target != cave:
        raise SystemExit(f'Entry {entry:#x} does not branch to reset/fill cave {cave:#x}')

    if args.probe == 'fill':
        expected_code = patch.fill_screen_code(0xFF00FF00, 0xE3940000, 3200 * 2136 * 4)
    else:
        expected_code = patch.entry_reset_code(args.reset_delay)
    cave_offset = patch.file_offset(cave)
    if data[cave_offset:cave_offset + len(expected_code)] != expected_code:
        raise SystemExit('Entry cave does not contain the expected probe instructions')

    report = {
        'schema': 1,
        'probe': args.probe,
        'payload_bytes': len(payload),
        'payload_sha256': sha256(payload),
        'boot_bytes': len(boot),
        'boot_sha256': sha256(boot),
        'embedded_kernel_sha256': sha256(kernel),
        'post_hmac_metadata_sha256': sha256(
            fat.read_file(kernel_name + '.crypto-hmac.json')
        ),
        'entry_va': f'{entry:#x}',
        'entry_target_va': f'{target:#x}',
        'probe_code_bytes': len(expected_code),
        'boot_ramdisk_matches_payload': True,
        'post_hmac_metadata_matches_kernel': True,
    }
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
