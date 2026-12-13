#!/usr/bin/env python3
"""Package a verified S0 or M6-F diagnostic kernel over the pinned M6E rollback image."""
import argparse
import json
from pathlib import Path
import runpy
import tempfile
import tomllib


SCRIPTS = Path(__file__).resolve().parent
BASE_BOOT = 'smp-s0-base-m6e-48787710953.img'
OUTPUT_BOOT = 'smp-s0-stages-24A446.img'
TOUCH_REQUEST_BOOT = 'm6f-touch-frame-24A446.img'
BOOT_SHA = '1e3fcbd02b5fad5fa88208a2b18817e3b0319edd9553cbe8755591d8970836c9'
PAYLOAD_SHA = 'df58dd124086696468a2b04fbd975c71c8258339568acb7e1fe8518e89271210'
KERNEL_SHA = 'fc95622c6f0c6592bac1b6447f026b478bc0a4a901209f8324cd0b43b30b62ec'
UEFI_SHA = '1e8b2df8ead7ddf28b410e36728b04070bc372aa46e9a01f7036f8869dfa79ef'
SEED_SHA = '7c5ba7883e75a8165d88d673ecaf351df1ad55a6a772689ad3d0de2045128a6a'
GOP_REF = 'f3e29a2401cf1242b4e2eaf2b89ef2dd2fcacbaa'
ARG = 'muyu-s0-diag=1'


def load(name):
    return runpy.run_path(str(SCRIPTS / name))


def s0_menu(raw):
    menu = tomllib.loads(raw.decode('utf-8'))
    if menu.get('boot') != {'default': 'xnu-console', 'timeout': 0}:
        raise ValueError('Expected the default M6E console entry')
    console, = [entry for entry in menu['entry'] if entry['id'] == menu['boot']['default']]
    if (console['type'], console['path'], console['initrd']) != (
            'xnu', 'Payloads/kernel.macho', 'Payloads/scratch-data.img'):
        raise ValueError('Unexpected S0 kernel or Data seed path')
    required = {'sheng-smp=0', 'armcpu-spi-ipi=0', 'sheng-data-persist=0', 'sheng-log=0',
                'native-ufs-root=1', 'native-ufs-allow-unverified=0', 'muyu-root-partition=unixnu'}
    console_required = {'muyu-panic-console=1', 'muyu-touch-drv=1', 'muyu-touch-latency=1'}
    forbidden = {'smp', 'armcpu-self-ipi', 'armcpu-diagnostics', 'muyu-logo-status', ARG.split('=')[0]}
    for entry in menu['entry']:
        if entry['type'] != 'xnu':
            continue
        tokens = entry['args'].split()
        keys = [token.split('=', 1)[0] for token in tokens]
        if forbidden.intersection(keys) or len(set(keys)) != len(keys):
            raise ValueError('Unexpected or ambiguous CPU/diagnostic arguments')
        required_for_entry = required | console_required if entry is console else required
        if not required_for_entry <= set(tokens):
            raise ValueError('Unexpected single-core or M6E boot configuration')
    flags = console['args']
    updated_flags = flags + ' ' + ARG
    if len(updated_flags.encode('utf-8')) > 1000:
        raise ValueError('S0 boot arguments exceed the 1000-byte limit')
    assignment = ('args = ' + json.dumps(flags)).encode('utf-8')
    if raw.count(assignment) != 1:
        raise ValueError('Expected one unambiguous default boot argument assignment')
    updated = raw.replace(assignment, ('args = ' + json.dumps(updated_flags)).encode('utf-8'), 1)
    console['args'] = updated_flags
    if tomllib.loads(updated.decode('utf-8')) != menu:
        raise ValueError('The menu change is not limited to the S0 switch')
    return updated, updated_flags


def check_inventory(fat, files):
    directories = {'': {'EFI'}, 'EFI': {'UniXNU'}, 'EFI/UniXNU': {'Payloads', 'unixnu.toml'},
                   'EFI/UniXNU/Payloads': {name.rsplit('/', 1)[1] for name in files
                                           if name.startswith('EFI/UniXNU/Payloads/')}}
    for path, expected in directories.items():
        cluster = fat.find(path)['cluster'] if path else fat.root_cluster
        entries = fat.entries(cluster)
        actual = {name for name, entry in entries.items() if name not in ('.', '..')
                  and not entry['attributes'] & 0x08}
        if actual != expected:
            raise ValueError(f'Unexpected FAT contents in {path or "/"}')
        for name in actual:
            full = f'{path}/{name}' if path else name
            if bool(entries[name]['attributes'] & 0x10) != (full in directories):
                raise ValueError(f'Unexpected FAT entry type: {full}')


def verified_kernel(work, verifier, sha, *, touch_request_trace=False):
    folder = work / 'kernel'
    linked = folder / 'kernel.macho'
    report = verifier['verify'](linked, json.loads((folder / 'kernel.json').read_bytes()),
                                json.loads((folder / 'gop-build-report.json').read_bytes()))
    exported = json.loads((folder / 'muyu-logo-verification.json').read_bytes())
    if (report['gop_revision'] != GOP_REF
            or any(exported.get(key) != value for key, value in report.items())):
        raise ValueError('CI report does not match the verified kernel and pinned GOP revision')
    trace = report.get('muyu_touch27', {})
    if touch_request_trace:
        if trace.get('touch_request_trace') != verifier['TOUCH_REQUEST_TRACE'] or 'lift_trace' in trace:
            raise ValueError('The linked kernel has no verified M6-F touch and display request timelines')
    elif trace.get('lift_trace') != 'bounded-queue-and-display-milestones' or 'touch_request_trace' in trace:
        raise ValueError('The linked kernel has no verified legacy S0 lift timeline; M6-F requires --touch-request-trace')
    kernel = linked.read_bytes()
    if sha(kernel) != report['kernel_sha256']:
        raise ValueError('Linked kernel changed during verification')
    probe = verifier['verify_s0_cpu_probe'](kernel)
    if not probe or probe != exported.get('muyu_s0_cpu_probe'):
        raise ValueError('CI report does not verify the linked S0 CPU probe')
    return kernel, probe


def write_payload(fat, original, files, changed, path, fat_type, reformat):
    if all(len(files[name]) <= len(fat.chain(fat.find(name)['cluster'])) * fat.cluster_bytes for name in changed):
        for name in changed:
            fat.write_file(name, files[name])
        with path.open('xb') as stream:
            stream.write(fat.data)
        mode = 'same-fat-layout'
    else:
        # The pinned kernel chain has no spare cluster. Rebuild only the FAT
        # container if the compiled diagnostic does not fit its allocation.
        reformat(path, files, len(original))
        mode = 'rebuilt-fat-layout'
    checked = fat_type(path)
    check_inventory(checked, files)
    if any(checked.read_file(name) != data for name, data in files.items()):
        raise ValueError('Packed S0 files differ from the verified inputs')
    packed = bytes(checked.data)
    if mode == 'same-fat-layout':
        for name, data in changed.items():
            checked.write_file(name, data)
        if checked.data != original:
            raise ValueError('Unexpected FAT change outside the kernel, integrity record and menu')
    return packed, mode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=Path, help='Archived SMP-S0-BASE M6E directory')
    parser.add_argument('verified_work', type=Path, help='Verified diagnostic CI directory containing kernel/')
    parser.add_argument('output', type=Path, help='A new output directory; never overwrite an existing image')
    parser.add_argument('--seal-script', type=Path, required=True)
    parser.add_argument('--touch-request-trace', action='store_true',
                        help='Require the verified M6-F trace and write the separate M6-F image')
    args = parser.parse_args()
    display = load('prepare-muyu-display-v0.py')
    touch = load('prepare-muyu-o81-tm-test.py')
    fat_type = load('prepare-m5-entry-probe.py')['Fat32']
    sha = display['sha']
    boot = (args.baseline / BASE_BOOT).read_bytes()
    fat = fat_type(args.baseline / 'payload.img')
    original = bytes(fat.data)
    if (sha(boot), sha(original), boot[-len(original):]) != (BOOT_SHA, PAYLOAD_SHA, original):
        raise ValueError('Expected the pinned M6E boot image and its byte-identical payload')
    config, kernel_path, integrity = display['CONFIG'], display['KERNEL'], display['HMAC_FILE']
    names = (config, kernel_path, integrity, *display['SIDECARS'])
    check_inventory(fat, names)
    files = {name: fat.read_file(name) for name in names}
    if (sha(files[kernel_path]), json.loads(files[integrity])['kernel_sha256'], sha(files[display['DATA_SEED']])) != (
            KERNEL_SHA, KERNEL_SHA, SEED_SHA):
        raise ValueError('The baseline kernel, integrity record or Data seed is not M6E')

    verifier = load('verify-muyu-logo-kernel.py')
    kernel, probe = verified_kernel(args.verified_work, verifier, sha, touch_request_trace=args.touch_request_trace)
    display['verify_root_policy_pair'](files, kernel)
    fw_offset, fw_bytes, tianma = touch['firmware_offset'], touch['FIRMWARE_BYTES'], touch['TM_FIRMWARE']
    old_start = fw_offset(files[kernel_path], tianma, sha)
    start = fw_offset(kernel, touch['FIRMWARE_SHA256'], sha)
    firmware = files[kernel_path][old_start:old_start + fw_bytes]
    updated_menu, flags = s0_menu(files[config])
    with tempfile.TemporaryDirectory() as staging:
        candidate, seal = display['seal'](kernel[:start] + firmware + kernel[start + fw_bytes:],
                                          args.seal_script, flags, Path(staging))
    if fw_offset(candidate, tianma, sha) != start:
        raise ValueError('Tianma firmware does not round-trip in the sealed kernel')
    if verifier['verify_s0_cpu_probe'](candidate) != probe:
        raise ValueError('S0 CPU probe no longer matches the CI report after packaging')

    changed = {name: files[name] for name in (kernel_path, integrity, config)}
    files.update({kernel_path: candidate, integrity: seal, config: updated_menu})
    args.output.mkdir(exist_ok=False)
    payload, layout = write_payload(fat, original, files, changed, args.output / 'payload.img',
                                    fat_type, display['reformat'])
    boot_path = args.output / (TOUCH_REQUEST_BOOT if args.touch_request_trace else OUTPUT_BOOT)
    report = display['compose'](boot, original, payload, boot_path)
    packed = boot_path.read_bytes()
    ramdisk = len(boot) - len(original)
    if (report['uefi_kernel_sha256'] != UEFI_SHA or packed[:16] != boot[:16]
            or packed[20:576] != boot[20:576] or packed[596:ramdisk] != boot[596:ramdisk]
            or packed[ramdisk:] != payload):
        raise ValueError('Unexpected change outside the v0 ramdisk size, image ID and payload')
    report.update(baseline_boot_sha256=BOOT_SHA, linked_kernel_sha256=sha(kernel), kernel_sha256=sha(candidate),
                  payload_sha256=sha(payload), firmware_sha256=tianma, menu_sha256=sha(updated_menu),
                  firmware_file_offset=hex(start), added_argument=ARG, fat_layout=layout,
                  sidecars_sha256={name: sha(files[name]) for name in display['SIDECARS']},
                  muyu_s0_cpu_probe=probe, status='offline-pass', device_tested=False)
    if args.touch_request_trace:
        report['touch_request_trace'] = verifier['TOUCH_REQUEST_TRACE']
    text = json.dumps(report, indent=2) + '\n'
    with (args.output / 'comparison.json').open('x', encoding='utf-8') as stream:
        stream.write(text)
    print(text, end='')


if __name__ == '__main__':
    main()
