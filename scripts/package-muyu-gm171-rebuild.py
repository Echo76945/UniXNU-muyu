#!/usr/bin/env python3
"""Package a macOS-rebuilt Muyu kernel and fresh Data seed into the v3 loader."""

import argparse
import hashlib
import json
from pathlib import Path
import runpy
import struct
import subprocess
import sys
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
                'sheng-gpu-metal=2', 'native-ufs-allow-unverified=0'}
    if not required <= set(tokens):
        raise ValueError('Board omits required driver or storage arguments')
    values = dict(token.split('=', 1) for token in tokens if '=' in token)
    storage = (values.get('muyu-root-partition'), values.get('sheng-data-persist'))
    if storage not in ((None, '2'), ('unixnu', '0')) or 'data-reset' in values:
        raise ValueError('Expected userdata persistent Data or historical unixnu RAM Data')
    if storage == (None, '2') and board['payload']['adt'].get('persistent_data') is not True:
        raise ValueError('Persistent userdata requires a persistent Data ADT')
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


def replace_runtime(files, runtime, core_scripts, directory):
    record = json.loads((runtime / 'rebuild-provenance.json').read_text(encoding='utf-8'))
    if (record['native_metal_commit'] != '6204e70f0a5725962f7c753c9b52c57cff886680'
            or record['mesa_tree'] != 'b72ff1eb2138026ed6aba524770899faabf7d7c8'
            or record['target'] != 'arm64e-apple-ios27.0'):
        raise ValueError('NativeMetal runtime provenance mismatch')
    bundle = runtime / 'NativeAdrenoMetalV2.bundle'
    executable = (bundle / 'NativeAdrenoMetalV2').read_bytes()
    worker = (runtime / 'NativeAdrenoShaderCacheWorker').read_bytes()
    if (sha(executable) != record['executable_sha256']
            or sha(worker) != record['air_worker']['sha256']):
        raise ValueError('NativeMetal executable hash mismatch')
    addon_name, = [name for name, body in files.items() if body[:8] == b'NGPUADD2']
    addon_script = runpy.run_path(str(core_scripts / 'addon-add-dir.py'))
    source = directory / 'original-addon.bin'
    source.write_bytes(files[addon_name])
    entries = addon_script['read'](source)
    prefix = 'addons/NativeAdrenoMetalV2.bundle/'
    replacements = [(prefix + path.relative_to(bundle).as_posix(),
                     0o755 if path.name == 'NativeAdrenoMetalV2' else 0o644, path.read_bytes())
                    for path in sorted(bundle.rglob('*')) if path.is_file()]
    replacements.append(('addons/NativeAdrenoShaderCacheWorker', 0o755, worker))
    replaced_names = {entry[0] for entry in replacements}
    entries = [entry for entry in entries if not entry[0].startswith(prefix)
               and entry[0] not in replaced_names] + replacements
    candidate = directory / 'rebuilt-addon.bin'
    addon_script['write'](candidate, entries)
    if addon_script['read'](candidate) != entries:
        raise ValueError('NativeMetal addon readback mismatch')
    files[addon_name] = candidate.read_bytes()
    trust_name = 'EFI/UniXNU/Payloads/kernel.macho.trustcache'
    original_trust = directory / 'original-trust.bundle'
    rebuilt_trust = directory / 'rebuilt-trust.bundle'
    original_trust.write_bytes(files[trust_name])
    hashes = (record['cdhash'], record['air_worker']['cdhash'])
    if any(len(bytes.fromhex(value)) != 20 for value in hashes):
        raise ValueError('Invalid runtime CDHash')
    subprocess.run([sys.executable, str(core_scripts / 'trust-append-module.py'),
                    str(original_trust), str(rebuilt_trust), *hashes], check=True)
    files[trust_name] = rebuilt_trust.read_bytes()
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--template', type=Path, required=True)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--seed', type=Path, required=True)
    parser.add_argument('--seed-provenance', type=Path, required=True)
    parser.add_argument('--runtime', type=Path, required=True)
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
    userdata = load('package-muyu-userdata.py')
    parts = package['split_boot'](template)
    board = tomllib.loads((SCRIPTS.parent / 'board.toml').read_text(encoding='utf-8'))
    persistent = 'sheng-data-persist=2' in board['payload']['kernel_args']
    kernel_dir = args.work / 'kernel'
    kernel = (kernel_dir / 'kernel.macho').read_bytes()
    provenance = json.loads((kernel_dir / 'rebuild-provenance.json').read_text(encoding='utf-8'))
    if provenance['core_revision'] != CORE_REVISION or provenance['kernel_sha256'] != sha(kernel):
        raise ValueError('Rebuilt kernel provenance mismatch')
    if provenance['physical_dram_profile_gib'] != 8:
        raise ValueError('Rebuilt kernel uses another DRAM profile')
    verification = json.loads((kernel_dir / 'muyu-logo-verification.json').read_text(encoding='utf-8'))
    checked = subprocess.check_output([
        sys.executable, str(SCRIPTS / 'verify-muyu-logo-kernel.py'), str(args.work),
        '--userland', '--prelink-data', '--launch-policy', '--touch', '--touch-latency'],
        text=True, encoding='utf-8')
    if json.loads(checked) != verification:
        raise ValueError('Downloaded kernel does not reproduce the CI verification')
    seed_provenance = json.loads(args.seed_provenance.read_text(encoding='utf-8'))
    if seed_provenance.get('skip_setup') is not False:
        raise ValueError('Expected first-install Data seed')

    with tempfile.TemporaryDirectory() as directory:
        temporary = Path(directory)
        source_payload = temporary / 'source.img'
        source_payload.write_bytes(parts['payload'])
        fat_type = load('prepare-m5-entry-probe.py')['Fat32']
        files = package['inventory'](fat_type(source_payload))
        runtime = replace_runtime(files, args.runtime, args.seal_script.parent, temporary)
        kernel_name = package['KERNEL']
        files[kernel_name + '.adt'] = memory_adt(files[kernel_name + '.adt'], validator)
        files[package['CONFIG']], flags = menu_for_board(files[package['CONFIG']], board)
        if persistent:
            seed_data = args.seed.read_bytes()
            userdata['check_seed'](seed_data, seed_provenance, validator)
            files[package['SEED']] = seed_data
            files[kernel_name + '.adt'] = userdata['persistent_adt'](files[kernel_name + '.adt'], validator)
        else:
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
        'root_partition': 'userdata' if persistent else 'unixnu',
        'data_persistence': 2 if persistent else 0,
        'kernel_rebuild': provenance,
        'native_metal_rebuild': runtime,
        'inactive_v1_metal_runtime': 'reused donor fallback; boot selects NativeMetal V2',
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
