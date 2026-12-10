#!/usr/bin/env python3
"""Package the verified Muyu Legacy display kernel for a temporary Fastboot boot."""
import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path
import plistlib
import runpy
import struct
import subprocess
import sys
import tempfile
import tomllib

SCRIPTS = Path(__file__).resolve().parent
CONFIG = 'EFI/UniXNU/unixnu.toml'
KERNEL = 'EFI/UniXNU/Payloads/kernel.macho'
HMAC_FILE = KERNEL + '.crypto-hmac.json'
SIDECARS = (KERNEL + '.adt', KERNEL + '.trustcache', KERNEL + '.vroot',
            'EFI/UniXNU/Payloads/scratch-data.img')
DATA_SEED = SIDECARS[-1]
ROOT_VOLUME_UUID = '2F8E6EED-68D5-4261-B8A3-12571BAA2DD4'
DISPLAY_ARGS = (
    'offline-mobile-graphics-load=1', 'offline-legacy-register=1', 'offline-legacy-phase=4',
    'offline-legacy-gop=1', 'offline-legacy-unit-scale=2', 'offline-legacy-pm=1',
    'offline-legacy-validate=1', 'offline-legacy-transfer=1', 'offline-legacy-cpu-present=1',
    'offline-legacy-default-surface=1',
)
TITLE = 'Muyu 24A446 GOP display'
SYSTEM_TITLE = 'Muyu 24A446 verified UFS boot'
CONSOLE_TITLE = 'Muyu 24A446 UFS boot with XNU console'
DISPLAY_TRACE_TITLE = 'Muyu 24A446 UFS boot with display trace'
CONSOLE_ARGS = '-v -bravearktextconsole'
DISPLAY_TRACE_ARG = 'muyu-display-trace=1'
LOGO_STATUS_ARG = 'muyu-logo-status=1'
USERLAND_ARGS = ('muyu-cryptex-view=1',)
PANIC_CONSOLE_ARG = 'muyu-panic-console=1'
CONSOLE_TIMEOUT_SECONDS = 5
UFS_ARGS = {
    'muyu-source-storage': '1',
    'native-ufs-root': '1',
    'native-ufs-smmu-takeover': '1',
    'native-ufs-allow-unverified': '0',
    'muyu-root-partition': 'unixnu',
}
PAGE = 4096
MIB = 1 << 20


def sha(data):
    return hashlib.sha256(data).hexdigest()


def align(size, boundary):
    return (size + boundary - 1) // boundary * boundary


def config_for_display(raw, ufs_root=False, console_entry=False, userland=False, default_console=False,
                       display_trace=False, logo_status=False):
    text = raw.decode('utf-8')
    parsed = tomllib.loads(text)
    entry, = [e for e in parsed['entry'] if e['id'] == 'xnu']
    args = entry['args'].split()
    if not {'muyu-source-storage=0', 'native-ufs-root=0', 'sheng-data-persist=0', 'sheng-log=0'} <= set(args):
        raise ValueError('Expected the verified temporary boot storage settings')
    if any(arg.startswith(('offline-legacy-', 'offline-mobile-graphics-')) for arg in args):
        raise ValueError('The baseline has unexpected display arguments')
    args = [a for a in args if a not in ('-v', '-bravearktextconsole') and not a.startswith(
        ('offline-hid-', 'muyu-touch-', 'sheng-touch-', 'muyu-buttons=', 'offline-key-events='))]
    title = TITLE
    if ufs_root:
        title = SYSTEM_TITLE
        args = [a for a in args if a.split('=', 1)[0] not in UFS_ARGS and not a.startswith('muyu-data-')]
        args.extend(f'{key}={value}' for key, value in UFS_ARGS.items())
    if userland:
        if not ufs_root:
            raise ValueError('The Cryptex view requires the verified UFS root')
        args.extend(USERLAND_ARGS)
    flags = ' '.join([*args, *DISPLAY_ARGS])
    if len(flags.encode()) > 1000:
        raise ValueError('Display arguments exceed the DarwinBoot command line limit')
    updated = text.replace(entry['title'], title, 1).replace(entry['args'], flags, 1)
    entry.update(title=title, args=flags)
    if console_entry:
        diagnostic_flags = console_flags(flags, userland, display_trace, logo_status)
        if len(diagnostic_flags.encode()) > 1000:
            raise ValueError('Console arguments exceed the DarwinBoot command line limit')
        diagnostic = dict(entry, id='xnu-console', title=DISPLAY_TRACE_TITLE if display_trace else CONSOLE_TITLE,
                          args=diagnostic_flags)
        parsed['entry'].append(diagnostic)
        updated = updated.rstrip() + '\n\n[[entry]]\n' + ''.join(
            f'{key} = {json.dumps(diagnostic[key])}\n' for key in ('id', 'title', 'type', 'path', 'initrd', 'args'))
    if default_console:
        if not (console_entry and userland):
            raise ValueError('The default console requires the userland panic console')
        if parsed['boot']['default'] != 'xnu' or parsed['boot']['timeout'] != -1:
            raise ValueError('Unexpected baseline boot default or timeout')
        timeout = 0 if display_trace else CONSOLE_TIMEOUT_SECONDS
        parsed['boot'].update(default='xnu-console', timeout=timeout)
        updated = updated.replace('default = "xnu"', 'default = "xnu-console"', 1).replace(
            'timeout = -1', f'timeout = {timeout}', 1)
    if tomllib.loads(updated) != parsed:
        raise ValueError('Unexpected change to boot configuration')
    return updated.encode('utf-8'), flags, title


def console_flags(flags, userland, display_trace=False, logo_status=False):
    args = f'{flags} {CONSOLE_ARGS}'
    if userland:
        args += f' {PANIC_CONSOLE_ARG}'
    if display_trace:
        args += f' {DISPLAY_TRACE_ARG}'
    if logo_status:
        args += f' {LOGO_STATUS_ARG}'
    return args


def replace_data_seed(files, seed, provenance):
    verify = runpy.run_path(str(SCRIPTS / 'verify-m5-adt.py'))['validate_packed_ramdisk']
    data = seed.read_bytes()
    verified = verify(data)
    report = json.loads(provenance.read_text(encoding='utf-8'))
    if (report['os_profile'], report['volume_uuid'], report['packed_sha256'], report['logical_bytes']) != (
            'ipados-27.0.1-24A446', '58B481F8-4243-4430-BF60-DDD1638D4C6E',
            verified['sha256'], 2 << 30) or verified['logical_bytes'] != 2 << 30:
        raise ValueError('The alternate Data seed does not match the verified 2 GiB Muyu seed')
    files[DATA_SEED] = data


def with_vnode_budget(data):
    adt = runpy.run_path(str(SCRIPTS / 'verify-m5-adt.py'))
    root, end = adt['parse_node'](data, 0, 0, '')
    if end != len(data):
        raise ValueError('Unexpected trailing ADT data')
    defaults, = [node for node in root.children if node.name == 'defaults']
    board = tomllib.loads((SCRIPTS.parent / 'board.toml').read_text(encoding='utf-8'))
    budget = struct.pack('<I', board['adt']['defaults']['u32']['kern.maxvnodes'])
    for prop in defaults.properties:
        if prop.name == 'kern.maxvnodes':
            if prop.value != budget:
                raise ValueError('ADT vnode budget differs from board.toml')
            return data
    start = defaults.offset
    add_property = runpy.run_path(str(SCRIPTS / 'make-adt-fstab.py'))['add_property']
    return data[:start] + add_property(data[start:], 'kern.maxvnodes', budget)


def with_no_home_button(data):
    parse_node = runpy.run_path(str(SCRIPTS / 'verify-m5-adt.py'))['parse_node']
    root, end = parse_node(data, 0, 0, '')
    if end != len(data) or root.name != 'device-tree':
        raise ValueError('Expected a complete Muyu ADT')
    board = tomllib.loads((SCRIPTS.parent / 'board.toml').read_text(encoding='utf-8'))
    buttons = board['adt']['buttons']
    names = buttons['strings']['button-names']
    home_type = buttons['u32']['home-button-type']
    if 'menu' in names or home_type != 2:
        raise ValueError('The Muyu ADT must describe a device without a Home button')
    properties = [
        ('compatible', buttons['string']['compatible'].encode() + b'\0'),
        ('device_type', buttons['string']['device_type'].encode() + b'\0'),
        ('button-names', b''.join(name.encode() + b'\0' for name in names)),
        ('home-button-type', struct.pack('<I', home_type)),
    ]
    existing = [child for child in root.children if child.name == 'buttons']
    if existing:
        actual = {prop.name: prop.value for prop in existing[0].properties if prop.name != 'name'}
        if len(existing) != 1 or actual != dict(properties) or existing[0].children:
            raise ValueError('Existing buttons node differs from the board profile')
        return data
    node = runpy.run_path(str(SCRIPTS / 'make-muyu-adt.py'))['node']
    return data[:4] + struct.pack('<I', len(root.children) + 1) + data[8:] + node('buttons', properties)


def verify_root_policy_pair(files, kernel):
    identity = runpy.run_path(str(SCRIPTS / 'gen-muyu-owner-identity.py'))
    adt = runpy.run_path(str(SCRIPTS / 'verify-m5-adt.py'))
    signed = identity['signed_policy_headers'](identity['SHIPPED_POLICIES'])
    bundle = files[KERNEL + '.vroot']
    offset = 32 + 16 * len(signed)
    if bundle[:32] != struct.pack('<8s3Q', b'VROOTB01', 1, len(signed), len(bundle)):
        raise ValueError('Invalid RootPolicies bundle header')
    for index, header in enumerate(signed):
        if (struct.unpack_from('<2Q', bundle, 32 + 16 * index) != (offset, len(header))
                or bundle[offset:offset + len(header)] != header):
            raise ValueError('RootPolicies sidecar differs from the signed 24A446 inputs')
        offset += len(header)
    if offset != len(bundle):
        raise ValueError('Unexpected data after the signed root policies')
    tree, _ = adt['parse_node'](files[KERNEL + '.adt'], 0, 0, '')
    chosen, = [node for node in adt['walk_nodes'](tree) if node.path == '/device-tree/chosen']
    identity_hash = hashlib.sha384((identity['BOOT_SET'] + '\0').encode()).digest()
    domain = (identity['DOMAIN'] + '\0').encode()
    header_digests = b''.join(hashlib.sha256(header).digest() for header in signed)
    for name, expected in (('boot-manifest-hash', identity_hash), ('owner-boot-manifest-domain', domain)):
        if adt['require_property'](chosen, name) != expected:
            raise ValueError(f'ADT {name} differs from the Muyu boot identity')
    matching = adt['require_property'](chosen, 'root-matching').removesuffix(b'\0')
    expected_match = {'IOProviderClass': 'IOMedia', 'IOPropertyMatch': {'UUID': ROOT_VOLUME_UUID}}
    if plistlib.loads(matching, fmt=plistlib.FMT_XML) != expected_match:
        raise ValueError('ADT root match differs from the 24A446 OS volume')
    if any(value not in kernel for value in (identity_hash, domain, header_digests)):
        raise ValueError('Compiled Muyu root policy identity differs from the payload')


def seal(kernel, script, flags, directory):
    staged = directory / 'kernel.macho'
    staged.write_bytes(kernel)
    env = dict(os.environ, UNIXNU_XNU_ARCH='arm64e', UNIXNU_IOS_VERSION='27.0')
    subprocess.run([sys.executable, str(script), str(staged), '--kernel-args', flags], check=True, env=env)
    sealed = staged.read_bytes()
    report = staged.with_suffix('.macho.crypto-hmac.json').read_bytes()
    meta = json.loads(report)
    at = int(meta['hmac_file_offset'], 16)
    start = int(meta['code_file_offset'], 16)
    end = start + meta['code_bytes']
    if not (0 <= at <= len(sealed) - 32 and 0 <= start < end <= len(sealed)):
        raise ValueError('POST seal metadata is out of bounds')
    expected = hmac.digest(b'\0', sealed[start:end], 'sha256')
    if (sealed[:at] != kernel[:at] or sealed[at + 32:] != kernel[at + 32:]
            or sealed[at:at + 32] != expected or meta['hmac_sha256'] != expected.hex()
            or meta['kernel_sha256'] != sha(sealed)):
        raise ValueError('POST integrity verification failed')
    return sealed, report


def reformat(path, files, minimum):
    from pyfatfs.PyFat import PyFat
    from pyfatfs.PyFatFS import PyFatFS

    size = max(minimum, align(sum(map(len, files.values())) + 4 * MIB, MIB))
    if size > 128 * MIB:
        raise ValueError('Display kernel exceeds the temporary boot packaging range')
    path.touch(exist_ok=False)
    fat = PyFat()
    fat.mkfs(str(path), PyFat.FAT_TYPE_FAT32, size=size, label='UNIXNU', volume_id=0x4d555955)
    fat.close()
    with PyFatFS(str(path)) as fs:
        fs.makedirs('EFI/UniXNU/Payloads')
        for name, data in files.items():
            fs.writebytes(name, data)
    # Clear the executable boot code in the partition-table area of both FAT boot sectors.
    with path.open('r+b') as stream:
        stream.seek(50)
        backup, = struct.unpack('<H', stream.read(2))
        for lba in (0, backup):
            stream.seek(lba * 512 + 446)
            stream.write(bytes(64))


def compose(template, old_payload, payload, output):
    if template[:8] != b'ANDROID!':
        raise ValueError('Invalid Android boot image')
    ksize, kaddr, rsize, raddr, second, saddr, tags, page, version, _ = struct.unpack_from('<10I', template, 8)
    if (kaddr, raddr, second, saddr, tags, page, version) != (0x8000, 0x1000000, 0, 0, 0x1e00000, PAGE, 0):
        raise ValueError('Unexpected Android v0 load geometry')
    start = PAGE + align(ksize, PAGE)
    if rsize != len(old_payload) or template[start:] != old_payload or len(payload) % PAGE:
        raise ValueError('Baseline boot image does not contain the verified FAT payload')
    kernel = template[PAGE:PAGE + ksize]

    def image_id(ramdisk):
        digest = hashlib.sha1()
        for data in (kernel, ramdisk, b''):
            digest.update(data)
            digest.update(struct.pack('<I', len(data)))
        return digest.digest()

    if template[576:596] != image_id(old_payload):
        raise ValueError('Baseline v0 image ID mismatch')
    prefix = bytearray(template[:start])
    struct.pack_into('<I', prefix, 16, len(payload))
    prefix[576:596] = image_id(payload)
    with output.open('xb') as stream:
        stream.write(prefix)
        stream.write(payload)
    image = output.read_bytes()
    if image[:start] != prefix or image[start:] != payload:
        raise ValueError('Android boot image did not round-trip')
    return {'boot_bytes': len(image), 'boot_sha256': sha(image), 'uefi_kernel_sha256': sha(kernel)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, required=True, help='Verified staged-fileset candidate directory')
    parser.add_argument('--work', type=Path, required=True, help='Verified CI directory containing kernel/')
    parser.add_argument('--seal-script', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--ufs-root', nargs=2, type=Path, metavar=('PACKED_DATA', 'PROVENANCE'),
                        help='Use the dedicated unixnu partition with a verified 2 GiB Data seed in memory')
    parser.add_argument('--console-entry', action='store_true',
                        help='Add an XNU text console entry to the verified UFS boot menu')
    parser.add_argument('--userland', action='store_true',
                        help='Enable the linked Cryptex view and preserve the first panic in the console entry')
    parser.add_argument('--default-console', action='store_true',
                        help='Select the userland console automatically (immediate with --display-trace)')
    parser.add_argument('--display-trace', action='store_true',
                        help='Add the linked display trace only to the console entry')
    parser.add_argument('--logo-status', action='store_true',
                        help='Show a compact status panel after frame presentation stalls (console only)')
    parser.add_argument('--vnode-budget', action='store_true',
                        help='Apply the board vnode budget to a previously built ADT')
    args = parser.parse_args()
    if args.console_entry and not args.ufs_root:
        parser.error('--console-entry requires --ufs-root')
    if args.userland and not (args.ufs_root and args.console_entry):
        parser.error('--userland requires --ufs-root and --console-entry')
    if args.default_console and not args.userland:
        parser.error('--default-console requires --userland')
    if args.display_trace and not args.userland:
        parser.error('--display-trace requires --userland')
    if args.logo_status and not args.display_trace:
        parser.error('--logo-status requires --display-trace')
    fat_type = runpy.run_path(str(SCRIPTS / 'prepare-m5-entry-probe.py'))['Fat32']
    verifier = runpy.run_path(str(SCRIPTS / 'verify-muyu-logo-kernel.py'))
    kernel = args.work / 'kernel'
    report = verifier['verify'](kernel / 'kernel.macho', json.loads((kernel / 'kernel.json').read_text()),
                                json.loads((kernel / 'gop-build-report.json').read_text()))
    ci = json.loads((kernel / 'muyu-logo-verification.json').read_text())
    kernel_data = (kernel / 'kernel.macho').read_bytes()
    if args.userland or 'amfi_stack_shift_site' in ci:
        report.update(verifier['verify_userland'](kernel_data))
    if 'prelink_data_bindings' in ci:
        report['prelink_data_bindings'] = verifier['verify_prelink_data'](kernel_data)
    if 'launch_policy' in ci:
        report['launch_policy'] = verifier['verify_launch_policy'](kernel_data)
    if args.display_trace or 'display_trace' in ci:
        report['display_trace'] = verifier['verify_display_trace'](kernel_data)
    if 'gui_sigbus' in ci:
        report['gui_sigbus'] = verifier['verify_gui_sigbus'](kernel_data)
    if args.logo_status:
        verifier['verify_logo_status'](kernel_data)
    if args.logo_status or 'logo_process_hooks' in ci:
        report['logo_process_hooks'] = verifier['verify_logo_process_hooks'](kernel_data)
    if 'logo_ui_trace' in ci:
        report['logo_ui_trace'] = verifier['verify_logo_ui_trace'](
            kernel_data, workloops=ci.get('logo_workloops', False), dependencies=ci.get('logo_wait_dependencies', False),
            receiver_workloop=ci.get('logo_receiver_workloop', False), ui_history=ci.get('logo_ui_history', False))
        for flag in ('logo_workloops', 'logo_wait_dependencies', 'logo_receiver_workloop', 'logo_ui_history'):
            if ci.get(flag):
                report[flag] = True
    if 'muyu_button_delivery' in ci and report.get('muyu_buttons27') is True:
        report['muyu_button_delivery'] = verifier['verify_button_delivery'](kernel / 'kernel.macho')
    if report != ci:
        differing = sorted(key for key in (report.keys() | ci.keys())
                           if key not in report or key not in ci or report[key] != ci[key])
        raise ValueError(f'Downloaded files do not match the CI display validation: {", ".join(differing)}')

    original = fat_type(args.baseline / 'payload.img')
    template = (args.baseline / 'muyu-m5-24A446-graphics-v0.img').read_bytes()
    baseline = json.loads((args.baseline / 'compose-report.json').read_text())
    if baseline['status'] != 'offline-pass' or (sha(original.data), sha(template)) != (
            baseline['payload_sha256'], baseline['boot_sha256']):
        raise ValueError('Baseline does not match its verification report')
    files = {name: original.read_file(name) for name in SIDECARS}
    sidecars = {name: sha(data) for name, data in files.items()}
    if sidecars != baseline['sidecars_sha256']:
        raise ValueError('Baseline sidecars differ from their verified hashes')
    if args.vnode_budget:
        files[KERNEL + '.adt'] = with_vnode_budget(files[KERNEL + '.adt'])
    if args.ufs_root:
        if b'muyu-root-partition\0' not in kernel_data:
            raise ValueError('The display kernel does not support a dedicated Muyu root partition')
        verify_root_policy_pair(files, kernel_data)
        replace_data_seed(files, *args.ufs_root)
    if args.console_entry and b'-bravearktextconsole\0' not in kernel_data:
        raise ValueError('The display kernel does not support the XNU text console')
    files[CONFIG], flags, title = config_for_display(original.read_file(CONFIG), bool(args.ufs_root),
                                                    args.console_entry, args.userland, args.default_console,
                                                    args.display_trace, args.logo_status)

    args.output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=args.output) as directory:
        # The console entry adds arguments, so the seal checks the superset of both entries.
        checked_flags = console_flags(flags, args.userland, args.display_trace, args.logo_status) if args.console_entry else flags
        files[KERNEL], files[HMAC_FILE] = seal(kernel_data, args.seal_script, checked_flags, Path(directory))
    payload = args.output / 'payload.img'
    if all(len(data) <= len(original.chain(original.find(name)['cluster'])) * original.cluster_bytes
           for name, data in files.items()):
        changed = [KERNEL, HMAC_FILE, CONFIG]
        if args.ufs_root:
            changed.append(DATA_SEED)
        if args.vnode_budget:
            changed.append(KERNEL + '.adt')
        for name in changed:
            original.write_file(name, files[name])
        payload.write_bytes(original.data)
    else:
        reformat(payload, files, len(original.data))
    readback = fat_type(payload)
    if any(readback.read_file(name) != data for name, data in files.items()):
        raise ValueError('The display payload has a FAT readback mismatch')
    check_adt = [sys.executable, str(SCRIPTS / 'verify-m5-adt.py'), '--payload', str(payload)]
    if args.default_console:
        check_adt.append('--default-console')
    if args.display_trace:
        check_adt.append('--display-trace')
    if args.logo_status:
        check_adt.append('--logo-status')
    if args.vnode_budget:
        check_adt.append('--vnode-budget')
    adt = subprocess.check_output(check_adt)
    (args.output / 'verify-adt.json').write_bytes(adt)
    # Reopen the original because the in-place FAT replacement is only in memory.
    report.update(compose(template, (args.baseline / 'payload.img').read_bytes(), readback.data,
                          args.output / 'muyu-m5-24A446-gop-v0.img'))
    report.update(status='offline-pass', menu_title=title, kernel_args_bytes=len(flags.encode()),
                  ufs_root_partition='unixnu' if args.ufs_root else None,
                  sealed_kernel_sha256=sha(files[KERNEL]), payload_bytes=len(readback.data),
                  payload_sha256=sha(readback.data), sidecars_sha256={name: sha(files[name]) for name in SIDECARS})
    if args.console_entry:
        report.update(console_menu_title=DISPLAY_TRACE_TITLE if args.display_trace else CONSOLE_TITLE,
                      console_kernel_args_bytes=len(checked_flags.encode()))
    if args.default_console:
        report.update(default_entry='xnu-console',
                      menu_timeout_seconds=0 if args.display_trace else CONSOLE_TIMEOUT_SECONDS)
    text = json.dumps(report, indent=2) + '\n'
    (args.output / 'compose-report.json').write_text(text)
    print(text, end='')


if __name__ == '__main__':
    main()
