#!/usr/bin/env python3
"""Prepare a RAM-only M5 image with an XNU entry probe.

This changes only a copy of the verified encrypted artifact's FAT32 payload and
the ramdisk field of the matching Android boot v4 image. It never modifies a
partition, the UEFI firmware volume, the boot header, or the DTB.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def align(value, boundary):
    return (value + boundary - 1) // boundary * boundary


class Fat32:
    def __init__(self, path):
        self.path = path
        self.data = bytearray(path.read_bytes())
        data = self.data
        if data[510:512] != b'\x55\xaa':
            raise SystemExit('Payload has no FAT boot signature')
        self.bytes_per_sector = struct.unpack_from('<H', data, 11)[0]
        self.sectors_per_cluster = data[13]
        self.reserved_sectors = struct.unpack_from('<H', data, 14)[0]
        self.fat_count = data[16]
        self.fat_sectors = struct.unpack_from('<I', data, 36)[0]
        self.root_cluster = struct.unpack_from('<I', data, 44)[0]
        self.cluster_bytes = self.bytes_per_sector * self.sectors_per_cluster
        self.fat_offset = self.reserved_sectors * self.bytes_per_sector
        self.data_offset = (self.reserved_sectors + self.fat_count * self.fat_sectors) * self.bytes_per_sector
        if self.bytes_per_sector not in (512, 1024, 2048, 4096) or not self.sectors_per_cluster:
            raise SystemExit('Unsupported FAT32 geometry')

    def next_cluster(self, cluster):
        offset = self.fat_offset + cluster * 4
        return struct.unpack_from('<I', self.data, offset)[0] & 0x0FFFFFFF

    def chain(self, cluster):
        result = []
        seen = set()
        while 2 <= cluster < 0x0FFFFFF8:
            if cluster in seen:
                raise SystemExit('FAT chain loop')
            seen.add(cluster)
            result.append(cluster)
            cluster = self.next_cluster(cluster)
        if not result:
            raise SystemExit('Empty FAT chain')
        return result

    def cluster_offset(self, cluster):
        return self.data_offset + (cluster - 2) * self.cluster_bytes

    def read_chain(self, cluster):
        chunks = []
        for item in self.chain(cluster):
            start = self.cluster_offset(item)
            chunks.append(bytes(self.data[start:start + self.cluster_bytes]))
        return b''.join(chunks)

    def write_chain(self, cluster, content):
        chain = self.chain(cluster)
        if len(chain) * self.cluster_bytes < len(content):
            raise SystemExit('Replacement does not fit the existing FAT chain')
        padded = content + bytes(len(chain) * self.cluster_bytes - len(content))
        for index, item in enumerate(chain):
            start = self.cluster_offset(item)
            amount = self.cluster_bytes
            self.data[start:start + amount] = padded[index * amount:(index + 1) * amount]

    @staticmethod
    def short_name(entry):
        raw = entry[:11]
        base = raw[:8].decode('ascii', 'replace').rstrip()
        extension = raw[8:11].decode('ascii', 'replace').rstrip()
        return base + ('.' + extension if extension else '')

    def entries(self, cluster):
        chain = self.chain(cluster)
        raw = self.read_chain(cluster)
        long_name = ''
        result = {}
        for offset in range(0, len(raw), 32):
            entry = raw[offset:offset + 32]
            if len(entry) != 32 or entry[0] == 0:
                continue
            if entry[0] == 0xE5:
                long_name = ''
                continue
            attributes = entry[11]
            if attributes == 0x0F:
                chars = entry[1:11] + entry[14:26] + entry[28:32]
                part = ''.join(chr(value) for value in struct.unpack('<13H', chars)
                               if value not in (0, 0xFFFF))
                long_name = part + long_name
                continue
            name = long_name or self.short_name(entry)
            long_name = ''
            high = struct.unpack_from('<H', entry, 20)[0]
            low = struct.unpack_from('<H', entry, 26)[0]
            result[name] = {
                'attributes': attributes,
                'cluster': high << 16 | low,
                'size': struct.unpack_from('<I', entry, 28)[0],
                'entry_offset': self.cluster_offset(chain[offset // self.cluster_bytes]) + offset % self.cluster_bytes,
            }
        return result

    def find(self, path):
        cluster = self.root_cluster
        entry = None
        parts = path.split('/')
        for index, part in enumerate(parts):
            entries = self.entries(cluster)
            if part not in entries:
                raise SystemExit(f'Missing payload path: {path}')
            entry = entries[part]
            if index + 1 < len(parts):
                if not entry['attributes'] & 0x10:
                    raise SystemExit(f'Payload path is not a directory: {part}')
                cluster = entry['cluster']
        return entry

    def read_file(self, path):
        entry = self.find(path)
        return self.read_chain(entry['cluster'])[:entry['size']]

    def write_file(self, path, content):
        entry = self.find(path)
        self.write_chain(entry['cluster'], content)
        struct.pack_into('<I', self.data, entry['entry_offset'] + 28, len(content))


def patch_boot_ramdisk(source, output, ramdisk):
    data = bytearray(source.read_bytes())
    if data[:8] != b'ANDROID!':
        raise SystemExit('Boot image has no Android magic')
    kernel_size = struct.unpack_from('<I', data, 8)[0]
    ramdisk_size = struct.unpack_from('<I', data, 12)[0]
    header_size = struct.unpack_from('<I', data, 20)[0]
    header_version = struct.unpack_from('<I', data, 40)[0]
    if header_version != 4 or header_size != 1584:
        raise SystemExit(f'Expected Android boot v4 header, got v{header_version}/{header_size}')
    if ramdisk_size != len(ramdisk):
        raise SystemExit(f'Ramdisk size changed: {len(ramdisk)} != {ramdisk_size}')
    kernel_offset = align(header_size, 4096)
    ramdisk_offset = align(kernel_offset + kernel_size, 4096)
    signature_size = struct.unpack_from('<I', data, 1580)[0]
    expected_size = align(ramdisk_offset + ramdisk_size, 4096) + signature_size
    if len(data) != expected_size:
        raise SystemExit(f'Unexpected boot image geometry: {len(data)} != {expected_size}')
    data[ramdisk_offset:ramdisk_offset + ramdisk_size] = ramdisk
    output.write_bytes(data)
    return {
        'header_bytes': header_size,
        'kernel_field_bytes': kernel_size,
        'kernel_field_sha256': hashlib.sha256(data[kernel_offset:kernel_offset + kernel_size]).hexdigest(),
        'ramdisk_offset': ramdisk_offset,
        'ramdisk_bytes': ramdisk_size,
        'signature_size': signature_size,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--payload', required=True, type=Path)
    parser.add_argument('--boot', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--seal-script', required=True, type=Path)
    parser.add_argument('--probe', choices=('fill', 'reset'), default='fill')
    parser.add_argument('--colour', type=lambda value: int(value, 0), default=0xFF00FF00)
    parser.add_argument('--fill-base', type=lambda value: int(value, 0), default=0xE3940000)
    parser.add_argument('--fill-size', default='3200x2136')
    parser.add_argument('--reset-delay', type=int, default=6)
    parser.add_argument('--menu-timeout', type=int)
    parser.add_argument('--menu-fallback-timeout', type=int)
    parser.add_argument('--menu-title')
    args = parser.parse_args()

    width = height = None
    if args.probe == 'fill':
        width, height = (int(value, 0) for value in args.fill_size.lower().split('x'))
        if width <= 0 or height <= 0 or width * height * 4 % 8:
            raise SystemExit('Fill geometry must be a positive byte count divisible by eight')
    elif not 1 <= args.reset_delay <= 60:
        raise SystemExit('Reset delay must be between 1 and 60 seconds')
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stem = f'muyu-m5-entry-{args.probe}'
    payload_path = args.output_dir / f'{stem}-payload.img'
    boot_path = args.output_dir / f'{stem}.img'
    if payload_path.exists():
        payload_path.unlink()
    if boot_path.exists():
        boot_path.unlink()

    fat = Fat32(args.payload)
    config_name = 'EFI/UniXNU/unixnu.toml'
    kernel_name = 'EFI/UniXNU/Payloads/kernel.macho'
    metadata_name = kernel_name + '.crypto-hmac.json'
    original_config = fat.read_file(config_name)
    original_kernel = fat.read_file(kernel_name)
    original_metadata = fat.read_file(metadata_name)
    patched_config = original_config
    if args.menu_title is not None:
        title_pattern = (
            rb'(?m)(^id[ \t]*=[ \t]*"xnu"[ \t]*\r?\n'
            rb'^title[ \t]*=[ \t]*)("[^"\r\n]*")'
        )
        title_replacement = (
            rb'\1' + f'{json.dumps(args.menu_title)}'.encode('ascii')
        )
        patched_config, replacements = re.subn(
            title_pattern, title_replacement, patched_config
        )
        if replacements != 1:
            raise SystemExit(
                f'Expected exactly one entry title line, found {replacements}'
            )
    if args.menu_timeout is not None:
        timeout_pattern = rb'(?m)^timeout[ \t]*=[ \t]*-?[0-9]+[ \t]*$'
        replacement = f'timeout = {args.menu_timeout}'.encode('ascii')
        if args.menu_fallback_timeout is not None:
            if args.menu_fallback_timeout < 1:
                raise SystemExit('Menu fallback timeout must be at least one second')
            replacement += (
                f'\nfallback_timeout = {args.menu_fallback_timeout}'.encode('ascii')
            )
        patched_config, replacements = re.subn(
            timeout_pattern, replacement, patched_config
        )
        if replacements != 1:
            raise SystemExit(
                f'Expected exactly one [boot] timeout line, found {replacements}'
            )
    with tempfile.TemporaryDirectory(prefix='m5-entry-fill-') as temporary:
        temporary = Path(temporary)
        kernel = temporary / 'kernel.macho'
        kernel.write_bytes(original_kernel)
        command = [
            shutil.which('python') or shutil.which('python3') or 'python',
            str(args.root / 'scripts/patch-xnu-entry-probe.py'),
            str(kernel),
        ]
        if args.probe == 'fill':
            command += [
                '--fill-screen', f'{args.colour:#x}',
                '--fill-base', f'{args.fill_base:#x}',
                '--fill-size', f'{width}x{height}',
            ]
        else:
            command += ['--reset-at-entry', '--reset-delay', str(args.reset_delay)]
        subprocess.run(command, check=True)
        environment_name = 'PYTHONPATH'
        environment = dict(__import__('os').environ)
        seal_dir = str(args.seal_script.resolve().parent)
        environment[environment_name] = seal_dir + (
            __import__('os').pathsep + environment[environment_name]
            if environment.get(environment_name) else ''
        )
        environment.setdefault('UNIXNU_XNU_ARCH', 'arm64e')
        environment.setdefault('UNIXNU_IOS_VERSION', '27.0.1')
        subprocess.run([
            shutil.which('python') or shutil.which('python3') or 'python',
            str(args.seal_script), str(kernel), '--kernel-args', '',
        ], check=True, env=environment)
        metadata = kernel.with_suffix(kernel.suffix + '.crypto-hmac.json').read_bytes()
        patched_kernel = kernel.read_bytes()
    fat.write_file(kernel_name, patched_kernel)
    fat.write_file(metadata_name, metadata)
    fat.write_file(config_name, patched_config)
    payload_path.write_bytes(fat.data)
    boot_report = patch_boot_ramdisk(args.boot, boot_path, bytes(fat.data))
    report = {
        'schema': 1,
        'purpose': f'RAM-only XNU entry {args.probe} diagnostic',
        'source_payload': {'path': str(args.payload), 'bytes': args.payload.stat().st_size,
                           'sha256': sha256(args.payload)},
        'source_boot': {'path': str(args.boot), 'bytes': args.boot.stat().st_size,
                        'sha256': sha256(args.boot)},
        'output_payload': {'path': str(payload_path), 'bytes': payload_path.stat().st_size,
                           'sha256': sha256(payload_path)},
        'output_boot': {'path': str(boot_path), 'bytes': boot_path.stat().st_size,
                        'sha256': sha256(boot_path), **boot_report},
        'kernel': {
            'original_sha256': hashlib.sha256(original_kernel).hexdigest(),
            'patched_sha256': hashlib.sha256(patched_kernel).hexdigest(),
            'original_crypto_metadata_bytes': len(original_metadata),
            'crypto_metadata_bytes': len(metadata),
            'crypto_metadata_sha256': hashlib.sha256(metadata).hexdigest(),
        },
        'config': {
            'original_sha256': hashlib.sha256(original_config).hexdigest(),
            'patched_sha256': hashlib.sha256(patched_config).hexdigest(),
            'menu_timeout': args.menu_timeout,
            'menu_fallback_timeout': args.menu_fallback_timeout,
            'menu_title': args.menu_title,
        },
        'probe': (
            {
                'type': 'whole-screen fill and park at XNU entry',
                'colour': f'{args.colour:#010x}',
                'fill_base': f'{args.fill_base:#x}',
                'fill_size': f'{width}x{height}',
                'framebuffer_bytes': width * height * 4,
            }
            if args.probe == 'fill' else
            {
                'type': 'delayed PSCI SYSTEM_RESET and park at XNU entry',
                'delay_seconds': args.reset_delay,
            }
        ),
        'safety': {'partition_written': False, 'boot_sent': False,
                   'firmware_volume_changed': False, 'dtb_changed': False},
    }
    report_path = args.output_dir / 'prepare-report.json'
    report_path.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
