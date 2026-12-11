#!/usr/bin/env python3
"""Package the pinned M5 UEFI kernel with a small, config-only FAT16 ramdisk."""

import argparse
import hashlib
import json
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tomllib


SECTOR = 512
TOTAL_SECTORS = 8192
FAT_SECTORS = 32
ROOT_ENTRIES = 512
PAGE = 4096
BASE_SHA256 = 'ccaabfbeed8554d6314f5d0db08934711d12376223fe11db46ef5c18b4cf893c'
MARKER = 'M5 V0 RAM FAT config read PASS'
CONFIG = f'''version = 1

[boot]
timeout = -1
fallback_timeout = 86400
default = "v0-ram-config"

[kits]
autoload = false

[[entry]]
id = "v0-ram-config"
title = "{MARKER}"
type = "action"
action = "exit"
'''.encode('ascii')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def dirent(name, attributes, cluster, size=0):
    return struct.pack('<11sB14xHI', name, attributes, cluster, size)


def lfn_entry(name, short_name):
    checksum = 0
    for char in short_name:
        checksum = (((checksum & 1) << 7) + (checksum >> 1) + char) & 255
    units = [ord(char) for char in name] + [0]
    units.extend([0xffff] * (13 - len(units)))
    return struct.pack('<B5HBBB6HH2H', 0x41, *units[:5], 0x0f, 0, checksum,
                       *units[5:11], 0, *units[11:])


def make_volume():
    volume = bytearray(TOTAL_SECTORS * SECTOR)
    volume[:11] = b'\xeb\x3c\x90MSDOS5.0'
    struct.pack_into('<HBHBHHBHHHII', volume, 11,
                     SECTOR, 1, 1, 2, ROOT_ENTRIES, TOTAL_SECTORS, 0xf8,
                     FAT_SECTORS, 32, 64, 0, 0)
    struct.pack_into('<BBBI11s8s', volume, 36, 0x80, 0, 0x29, 0x4d355630,
                     b'NO NAME    ', b'FAT16   ')
    volume[510:512] = b'\x55\xaa'
    for start in (SECTOR, (1 + FAT_SECTORS) * SECTOR):
        struct.pack_into('<5H', volume, start, 0xfff8, 0xffff, 0xffff, 0xffff, 0xffff)

    # Clusters 2, 3, and 4 hold EFI, UniXNU, and the config, respectively.
    root = (1 + 2 * FAT_SECTORS) * SECTOR
    data = root + ROOT_ENTRIES * 32
    volume[root:root + 32] = dirent(b'EFI        ', 0x10, 2)
    efi = (dirent(b'.          ', 0x10, 2) + dirent(b'..         ', 0x10, 0)
           + dirent(b'UNIXNU     ', 0x10, 3))
    volume[data:data + len(efi)] = efi
    short_name = b'UNIXNU~1TOM'
    unixnu = (dirent(b'.          ', 0x10, 3) + dirent(b'..         ', 0x10, 2)
              + lfn_entry('unixnu.toml', short_name)
              + dirent(short_name, 0x20, 4, len(CONFIG)))
    volume[data + SECTOR:data + SECTOR + len(unixnu)] = unixnu
    if len(CONFIG) > SECTOR:
        raise ValueError('Config exceeds its single-cluster allocation')
    volume[data + 2 * SECTOR:data + 2 * SECTOR + len(CONFIG)] = CONFIG
    return bytes(volume)


def verify_volume(data):
    reader = runpy.run_path(str(Path(__file__).with_name('unpack-data-seed.py')))
    volume = reader['Volume'](data, 0)
    if (data[510:512] != b'\x55\xaa' or not volume.sane() or volume.bits != 16
            or volume.total * volume.bytes_per_sector != len(data)):
        raise ValueError('Invalid FAT16 geometry')
    clusters = (len(data) - volume.data_at) // volume.cluster_bytes
    if not 4085 <= clusters < 65525 or (clusters + 2) * 2 > volume.fat_sectors * volume.bytes_per_sector:
        raise ValueError('Invalid FAT16 cluster count')
    cluster, size = volume.find('unixnu.toml', path=('EFI', 'UNIXNU'))
    if cluster is None or size != len(CONFIG) or list(volume.chain(cluster)) != [cluster]:
        raise ValueError('Invalid FAT16 configuration entry')
    start = volume.cluster_offset(cluster)
    config = data[start:start + size]
    if config != CONFIG or tomllib.loads(config.decode('ascii'))['entry'] != [
        {'id': 'v0-ram-config', 'title': MARKER, 'type': 'action', 'action': 'exit'}
    ]:
        raise ValueError('The FAT reader did not recover the single diagnostic entry')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', required=True, type=Path)
    parser.add_argument('--mkbootimg', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    boot = runpy.run_path(str(Path(__file__).with_name('compose-m5-v0-transport.py')))
    base = boot['read_v4'](args.base)
    if digest(base['image']) != BASE_SHA256 or base['ramdisk'] or base['os_version']:
        raise SystemExit('Unexpected UEFI base boot image')
    kernel = base['kernel']
    volume = make_volume()
    verify_volume(volume)

    args.output_dir.mkdir(parents=True, exist_ok=False)
    kernel_path = args.output_dir / 'uefi-kernel.bin'
    volume_path = args.output_dir / 'muyu-m5-config-fat16.img'
    candidate = args.output_dir / 'muyu-m5-config-only-v0.img'
    kernel_path.write_bytes(kernel)
    volume_path.write_bytes(volume)
    subprocess.run([
        sys.executable, str(args.mkbootimg), '--header_version', '0', '--base', '0',
        '--pagesize', str(PAGE), '--kernel_offset', '0x8000', '--tags_offset', '0x1e00000',
        '--ramdisk_offset', '0x1000000', '--kernel', str(kernel_path),
        '--ramdisk', str(volume_path), '-o', str(candidate),
    ], check=True)
    image = candidate.read_bytes()
    ramdisk_start = PAGE + boot['align'](len(kernel), PAGE)
    if (image[:8] != b'ANDROID!'
            or struct.unpack_from('<10I', image, 8) != (
                len(kernel), 0x8000, len(volume), 0x1000000, 0, 0, 0x1e00000, PAGE, 0, 0)
            or image[PAGE:PAGE + len(kernel)] != kernel
            or any(image[PAGE + len(kernel):ramdisk_start])
            or image[ramdisk_start:] != volume
            or image[576:596] != boot['boot_image_id'](kernel, volume)):
        raise SystemExit('Packed v0 image failed round-trip checks')
    verify_volume(image[ramdisk_start:])
    report = {
        'marker': MARKER,
        'base_sha256': BASE_SHA256,
        'kernel_sha256': digest(kernel),
        'fat_bytes': len(volume),
        'fat_sha256': digest(volume),
        'boot_path': candidate.resolve().as_posix(),
        'boot_bytes': len(image),
        'boot_sha256': digest(image),
        'device_tested': False,
    }
    rendered = json.dumps(report, indent=2) + '\n'
    (args.output_dir / 'compose-report.json').write_text(rendered, encoding='ascii')
    print(rendered, end='')


if __name__ == '__main__':
    main()
