#!/usr/bin/env python3
"""Assemble the Muyu v0 RAM boot control with the original XNU instructions."""

import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tempfile
import tomllib


SCRIPTS = Path(__file__).resolve().parent
PAGE = 4096
PAYLOAD_SIZE = 94 * 1024 * 1024
KERNEL = 'EFI/UniXNU/Payloads/kernel.macho'
CONFIG = 'EFI/UniXNU/unixnu.toml'
SIDECARS = (KERNEL + '.adt', KERNEL + '.trustcache', KERNEL + '.vroot',
            'EFI/UniXNU/Payloads/scratch-data.img')
BASELINE_RUN = 47537570686


def sha(data):
    return hashlib.sha256(data).hexdigest()


def align(size):
    return (size + PAGE - 1) & ~(PAGE - 1)


def restore_payload(inputs, seal_script, output):
    fat_type = runpy.run_path(str(SCRIPTS / 'prepare-m5-entry-probe.py'))['Fat32']
    evidence = json.loads((inputs / 'artifact-verification.json').read_text(encoding='utf-8'))
    if evidence['run'] != BASELINE_RUN:
        raise ValueError('unexpected baseline CI run')
    original = (inputs / 'kernel.macho').read_bytes()
    fat = fat_type(inputs / 'payload.img')
    if sha(original) != evidence['kernel_sha256'] or sha(fat.data) != evidence['payload_sha256']:
        raise ValueError('kernel or payload differs from the verified CI artifact')
    if len(fat.data) != PAYLOAD_SIZE or fat.bytes_per_sector != 512:
        raise ValueError('unexpected payload FAT geometry')

    text = fat.read_file(CONFIG).decode('utf-8')
    parsed = tomllib.loads(text)
    entry, = [entry for entry in parsed['entry'] if entry['id'] == 'xnu']
    if (parsed['boot']['timeout'] != -1 or entry['title'] != 'M5 XNU before first fixup'
            or entry['path'] != 'Payloads/kernel.macho'):
        raise ValueError('unexpected XNU menu configuration')
    # Use the graphics mode and keep storage settings from the temporary boot
    # control. The 24A446 system volume is a separate milestone.
    args = entry['args'].split()
    args.remove('-bravearktextconsole')
    for option in ('muyu-source-storage=0', 'native-ufs-root=0', 'sheng-data-persist=0'):
        if option not in args:
            raise ValueError(f'expected temporary-boot setting {option}')
    new_args = ' '.join(args)
    title = 'M5 Muyu 24A446 graphics boot'
    updated = text.replace(entry['args'], new_args, 1).replace(entry['title'], title, 1)
    entry.update(args=new_args, title=title)
    if tomllib.loads(updated) != parsed:
        raise ValueError('unexpected change to boot configuration')

    with tempfile.TemporaryDirectory(prefix='muyu-seal-') as temp:
        kernel_path = Path(temp) / 'kernel.macho'
        kernel_path.write_bytes(original)
        env = dict(os.environ, UNIXNU_XNU_ARCH='arm64e', UNIXNU_IOS_VERSION='27.0.1')
        subprocess.run([sys.executable, str(seal_script), str(kernel_path), '--kernel-args', new_args],
                       check=True, env=env)
        sealed = kernel_path.read_bytes()
        metadata = kernel_path.with_suffix('.macho.crypto-hmac.json').read_bytes()
    post = json.loads(metadata)
    mac_at = int(post['hmac_file_offset'], 16)
    code_at = int(post['code_file_offset'], 16)
    code_size = post['code_bytes']
    if not (0 <= mac_at <= len(sealed) - 32 and 0 <= code_at < code_at + code_size <= len(sealed)):
        raise ValueError('invalid POST metadata offsets')
    mac = hmac.digest(b'\0', sealed[code_at:code_at + code_size], 'sha256')
    if (sealed[:mac_at] != original[:mac_at] or sealed[mac_at + 32:] != original[mac_at + 32:]
            or sealed[mac_at:mac_at + 32] != mac or post['hmac_sha256'] != mac.hex()
            or post['kernel_sha256'] != sha(sealed)):
        raise ValueError('the seal changed bytes outside the kernel POST integrity field')

    sidecars = {name: sha(fat.read_file(name)) for name in SIDECARS}
    files = {KERNEL: sealed, KERNEL + '.crypto-hmac.json': metadata, CONFIG: updated.encode('utf-8')}
    for name, data in files.items():
        fat.write_file(name, data)
    output.write_bytes(fat.data)
    check = fat_type(output)
    if any(check.read_file(name) != data for name, data in files.items()):
        raise ValueError('updated FAT files did not round-trip')
    if any(sha(check.read_file(name)) != digest for name, digest in sidecars.items()):
        raise ValueError('a payload sidecar changed')
    return {'menu_title': title, 'kernel_sha256': sha(sealed), 'payload_sha256': sha(check.data),
            'sidecars_sha256': sidecars, 'original_xnu_instructions': True}


def compose(uefi, payload, output):
    image = uefi.read_bytes()
    ramdisk = payload.read_bytes()
    boot_fields = runpy.run_path(str(SCRIPTS / 'compose-m5-uefi-payload.py'))['boot_fields']
    fields = boot_fields(image, 'CI UEFI image')
    if fields['ramdisk_size'] != 0 or not fields['kernel_size']:
        raise ValueError('expected a firmware-only Android v4 boot image')
    if len(ramdisk) != PAYLOAD_SIZE:
        raise ValueError('expected a 94 MiB FAT ramdisk')
    start = fields['kernel_offset']
    kernel = image[start:start + fields['kernel_size']]
    report = json.loads(uefi.with_name('boot.json').read_text(encoding='utf-8'))
    if sha(image) != report['image_sha256'] or sha(kernel) != report['kernel_sha256']:
        raise ValueError('CI boot image and its verification report differ')

    # Same addresses as the Muyu temporary v0 image already booted on hardware.
    geometry = (len(kernel), 0x8000, len(ramdisk), 0x1000000, 0, 0, 0x1e00000, PAGE, 0, 0)
    digest = hashlib.sha1()
    for data in (kernel, ramdisk, b''):
        digest.update(data)
        digest.update(struct.pack('<I', len(data)))
    header = bytearray(PAGE)
    struct.pack_into('<8s10I', header, 0, b'ANDROID!', *geometry)
    header[576:596] = digest.digest()
    with output.open('xb') as stream:
        stream.write(header)
        stream.write(kernel)
        stream.write(bytes(align(len(kernel)) - len(kernel)))
        stream.write(ramdisk)

    result = output.read_bytes()
    payload_at = PAGE + align(len(kernel))
    if (result[:PAGE] != header or len(result) != payload_at + len(ramdisk)
            or result[PAGE:PAGE + len(kernel)] != kernel or any(result[PAGE + len(kernel):payload_at])
            or result[payload_at:] != ramdisk):
        raise ValueError('v0 boot image did not round-trip')
    return {'boot_bytes': len(result), 'boot_sha256': sha(result), 'uefi_kernel_sha256': sha(kernel)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--seal-script', type=Path, required=True)
    parser.add_argument('--uefi', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    payload = args.output / 'payload.img'
    report = restore_payload(args.inputs, args.seal_script, payload)
    if args.uefi:
        report.update(compose(args.uefi, payload, args.output / 'muyu-m5-24A446-graphics-v0.img'))
    adt = subprocess.check_output([sys.executable, str(SCRIPTS / 'verify-m5-adt.py'), '--payload', str(payload)])
    (args.output / 'verify-adt.json').write_bytes(adt)
    report.update(status='offline-pass', device_tested=False)
    text = json.dumps(report, indent=2) + '\n'
    (args.output / 'compose-report.json').write_text(text, encoding='utf-8')
    print(text, end='')


if __name__ == '__main__':
    main()
