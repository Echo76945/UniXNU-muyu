#!/usr/bin/env python3
"""Package a macOS-rebuilt Muyu kernel and fresh Data seed into the v3 loader."""

import argparse
import hashlib
import json
from pathlib import Path
import runpy
import struct
import tempfile
import tomllib


SCRIPTS = Path(__file__).resolve().parent
V3_SHA256 = 'db456a23fae86cceae798b13a9fa7242eb8315fb763fe76cc78262e4778d3ab6'
CORE_REVISION = 'c0d82c0a52884217aca1e56eecf35453675bf2f9'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load(name):
    return runpy.run_path(str(SCRIPTS / name))


def memory_adt(data, validator):
    tree, end = validator['parse_node'](data, 0, 0, '')
    if end != len(data):
        raise ValueError('Trailing ADT bytes')
    chosen, = [child for child in tree.children if child.name == 'chosen']
    props = {prop.name: prop for prop in chosen.properties}
    if props['darwinboot-memory-size'].value != struct.pack('<Q', 0x130000000):
        raise ValueError('Unexpected v3 DarwinBoot window')
    if props['dram-base'].value != struct.pack('<Q', 0x80000000):
        raise ValueError('Unexpected v3 DRAM base')
    if len(props['dram-size'].value) != 8:
        raise ValueError('Unexpected DRAM field length')
    result = bytearray(data)
    at = props['dram-size'].offset
    result[at:at + 8] = struct.pack('<Q', 8 << 30)
    if result[:at] != data[:at] or result[at + 8:] != data[at + 8:]:
        raise ValueError('Unexpected ADT modification')
    return bytes(result)


def menu_for_board(raw, board):
    menu = tomllib.loads(raw.decode('utf-8'))
    flags = ' '.join(board['payload']['kernel_args'])
    tokens = flags.split()
    keys = [token.split('=', 1)[0] for token in tokens]
    if len(keys) != len(set(keys)) or len(flags.encode()) > 1000:
        raise ValueError('Invalid board boot arguments')
    required = {'muyu-touch-drv=1', 'muyu-buttons=1', 'usb=1', 'sheng-gpu-addon=1',
                'sheng-gpu-metal=2', 'muyu-root-partition=unixnu', 'sheng-data-persist=0',
                'native-ufs-allow-unverified=0'}
    if not required <= set(tokens):
        raise ValueError('Board omits required driver or storage arguments')
    text = raw.decode('utf-8')
    for entry in menu['entry']:
        if entry['type'] != 'xnu':
            continue
        old = 'args = ' + json.dumps(entry['args'])
        if text.count(old) != 1:
            raise ValueError('Ambiguous menu arguments')
        text = text.replace(old, 'args = ' + json.dumps(flags), 1)
        entry['args'] = flags
    if tomllib.loads(text) != menu:
        raise ValueError('Menu did not round-trip')
    return text.encode('utf-8'), flags


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--template', type=Path, required=True)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--seed', type=Path, required=True)
    parser.add_argument('--seed-provenance', type=Path, required=True)
    parser.add_argument('--seal-script', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or args.output.with_suffix('.img.json').exists():
        parser.error('Output already exists')
    template = args.template.read_bytes()
    if sha(template) != V3_SHA256:
        raise ValueError('Template differs from the verified v3 image')
    package = load('package-gm171-m6e.py')
    display = load('prepare-muyu-display-v0.py')
    validator = load('verify-m5-adt.py')
    parts = package['split_boot'](template)
    board = tomllib.loads((SCRIPTS.parent / 'board.toml').read_text(encoding='utf-8'))
    kernel_dir = args.work / 'kernel'
    kernel = (kernel_dir / 'kernel.macho').read_bytes()
    provenance = json.loads((kernel_dir / 'rebuild-provenance.json').read_text(encoding='utf-8'))
    if provenance['core_revision'] != CORE_REVISION or provenance['kernel_sha256'] != sha(kernel):
        raise ValueError('Rebuilt kernel provenance mismatch')
    if provenance['physical_dram_profile_gib'] != 8:
        raise ValueError('Rebuilt kernel uses another DRAM profile')
    verification = json.loads((kernel_dir / 'muyu-logo-verification.json').read_text(encoding='utf-8'))
    seed_provenance = json.loads(args.seed_provenance.read_text(encoding='utf-8'))
    if seed_provenance.get('skip_setup') is not False:
        raise ValueError('Expected first-install Data seed')

    with tempfile.TemporaryDirectory() as directory:
        temporary = Path(directory)
        source_payload = temporary / 'source.img'
        source_payload.write_bytes(parts['payload'])
        fat_type = load('prepare-m5-entry-probe.py')['Fat32']
        files = package['inventory'](fat_type(source_payload))
        kernel_name = package['KERNEL']
        files[kernel_name + '.adt'] = memory_adt(files[kernel_name + '.adt'], validator)
        files[package['CONFIG']], flags = menu_for_board(files[package['CONFIG']], board)
        display['replace_data_seed'](files, args.seed, args.seed_provenance)
        display['verify_root_policy_pair'](files, kernel)
        files[kernel_name], files[kernel_name + '.crypto-hmac.json'] = display['seal'](
            kernel, args.seal_script, flags, temporary)
        seed = validator['validate_packed_ramdisk'](files[package['SEED']])
        trust = validator['validate_trust_cache'](files[kernel_name + '.trustcache'])
        span = validator['kernel_span'](files[kernel_name])
        payload_path = temporary / 'rebuilt.img'
        display['reformat'](payload_path, files, len(parts['payload']))
        if package['inventory'](fat_type(payload_path)) != files:
            raise ValueError('FAT readback mismatch')
        payload = payload_path.read_bytes()
        args.output.parent.mkdir(parents=True, exist_ok=True)
        image_report = display['compose'](template, parts['payload'], payload, args.output)

    final = package['split_boot'](args.output.read_bytes())
    if final['field'] != parts['field'] or final['payload'] != payload:
        raise ValueError('Final image failed verification')
    report = {
        **image_report,
        'status': 'offline-pass',
        'template_sha256': V3_SHA256,
        'uefi_field_byte_identical_to_v3': True,
        'uefi_fd_sha256': sha(final['fd']),
        'physical_dram_profile_gib': 8,
        'owned_memory_request_gib': 4.75,
        'memory_layout_verified_on_device': False,
        'passcode_policy': 'fresh first-install state; choose no passcode during setup',
        'passcode_state_verified_on_device': False,
        'device_boot_verified': False,
        'kernel_rebuild': provenance,
        'kernel_verification': verification,
        'kernel_span': span,
        'seed': seed,
        'seed_provenance': seed_provenance,
        'trust': trust,
        'boot_arg_bytes': len(flags.encode()),
        'files': {name: {'bytes': len(data), 'sha256': sha(data)} for name, data in files.items()},
    }
    args.output.with_suffix('.img.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(image_report, indent=2))


if __name__ == '__main__':
    main()
