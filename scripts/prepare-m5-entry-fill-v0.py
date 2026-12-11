#!/usr/bin/env python3
"""Package an existing M5 payload with the device-tested v0 UEFI."""

import argparse
import hashlib
import json
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tomllib


SMALL_BOOT_SHA256 = '0670d7adb00761b8d10f26ab43b9565dae08723125e58c544cda0f2c61c044a1'
PAYLOAD_SHA256 = '460d7bac075d6ae08dfc86c65aa68dba0553eb105dd073dd030c3a62288dca5a'
CONFIG_PATH = 'EFI/UniXNU/unixnu.toml'
POST_MMU_TITLE = 'M5 V0 RAM XNU post-MMU probe'
POST_MMU_DELAY = 17
PLATFORM_INIT_TITLE = 'M5 V0 RAM XNU platform-init probe'
PLATFORM_INIT_BEFORE_TITLE = 'M5 V0 RAM XNU before platform-init probe'
PLATFORM_INIT_BEFORE_MENU = 'M5 XNU before platform init'
ARM_INIT_TITLE = 'M5 XNU arm_init entry'
ARM_INIT_PROLOGUE_TITLE = 'M5 XNU after arm_init prologue'
ARM_INIT_FIXUP_TITLE = 'M5 XNU before first fixup'
KC_HEADER_TITLE = 'M5 XNU before KC header'
PLATFORM_INIT_DELAY = 23
CONSOLE_PAYLOAD_SHA256 = 'cc1afd96c793b63aeb046789f473d3a7006db23fe7070519aef0e4cc41eb80af'
CONSOLE_KERNEL_SHA256 = '3eb44c45f18dc96f9602c387a751a314490291b03fd20dd949044f937e47fc87'
STORAGE_ARGS = {
    b'muyu-source-storage=1': b'muyu-source-storage=0',
    b'native-ufs-root=1': b'native-ufs-root=0',
    b'native-ufs-smmu-takeover=1': b'native-ufs-smmu-takeover=0',
    b'sheng-data-persist=2': b'sheng-data-persist=0',
    b'sheng-log=1': b'sheng-log=0',
}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def with_probe_menu(original, title, storage_args):
    updated = original.replace(b'timeout = 0\n', b'timeout = -1\nfallback_timeout = 86400\n', 1)
    updated = updated.replace(b'title = "muyu first boot: source 4K XNU to console"',
                              f'title = "{title}"'.encode('ascii'), 1)
    expected = tomllib.loads(original.decode('utf-8'))
    expected['boot'].update(timeout=-1, fallback_timeout=86400)
    entry = expected['entry'][0]
    entry['title'] = title
    boot_args = entry['args'].split()
    for source, replacement in storage_args.items():
        if boot_args.count(source.decode('ascii')) != 1:
            raise ValueError(f'Unexpected storage boot argument: {source!r}')
        boot_args[boot_args.index(source.decode('ascii'))] = replacement.decode('ascii')
        updated = updated.replace(source, replacement, 1)
    entry['args'] = ' '.join(boot_args)
    if tomllib.loads(updated.decode('utf-8')) != expected:
        raise ValueError('Unexpected changes to the candidate configuration')
    return updated


def post_mmu_config(original, title=POST_MMU_TITLE, menu_title=None):
    expected = tomllib.loads(original.decode('utf-8'))
    boot = expected['boot']
    entries = expected['entry']
    if boot.get('timeout') != -1 or boot.get('default') != 'xnu' or 'fallback_timeout' in boot:
        raise ValueError('Unexpected post-MMU menu timing or default')
    if ([e['id'] for e in entries] != ['xnu', 'reset', 'shutdown']
            or entries[0]['title'] != title or entries[0]['type'] != 'xnu'):
        raise ValueError('Unexpected post-MMU menu entries')
    boot_args = [arg.partition('=') for arg in entries[0]['args'].split()]
    for arg in STORAGE_ARGS.values():
        key, _, value = arg.decode('ascii').partition('=')
        if [v for k, _, v in boot_args if k == key] != [value]:
            raise ValueError(f'Unexpected post-MMU boot argument: {key}')
    boot['fallback_timeout'] = 86400
    updated = original.replace(b'timeout = -1\n', b'timeout = -1\nfallback_timeout = 86400\n', 1)
    if menu_title is not None:
        entries[0]['title'] = menu_title
        updated = updated.replace(f'title = "{title}"'.encode('ascii'),
                                  f'title = "{menu_title}"'.encode('ascii'), 1)
    if tomllib.loads(updated.decode('utf-8')) != expected:
        raise ValueError('The post-MMU menu rewrite did not round-trip')
    return updated


def verify_post_mmu_probe(original, kernel, platform_init=False, prelink_dir=None,
                          platform_init_before=False, arm_init=False, kc_header=False,
                          arm_init_prologue=False, arm_init_fixup=False):
    patch = runpy.run_path(str(Path(__file__).with_name('patch-xnu-entry-probe.py')))
    patch['load_segments'](original)
    entry = patch['unixthread_pc'](original)
    if len(kernel) != len(original) or patch['unixthread_pc'](kernel) != entry:
        raise ValueError('Post-MMU probe unexpectedly changed the kernel layout')

    def word(data, va):
        return struct.unpack_from('<I', data, patch['file_offset'](va))[0]

    b = word(original, entry)
    if b >> 26 != 5:
        raise ValueError('Original XNU entry is not a direct branch')
    first_cpu = entry + ((b & 0x3ffffff) - ((b >> 25 & 1) << 26)) * 4
    seq = {0: 0xd5181000, 4: 0xd5033fdf, 0x20: 0xd2a00600, 0x24: 0xd5181040}
    matches = [va for va in range(first_cpu, first_cpu + 0x1000, 4)
               if all(word(original, va + off) == value for off, value in seq.items())]
    if len(matches) != 1:
        raise ValueError('Could not locate a unique MMU enable sequence')
    mmu = matches[0]
    site, stage, first, delay = mmu + 0x20, 3, 0xd2a00600, POST_MMU_DELAY
    if platform_init or arm_init or kc_header or arm_init_prologue or arm_init_fixup:
        if word(kernel, site) != word(original, site):
            raise ValueError('The old MMU checkpoint must not stop the boot')
        image = runpy.run_path(str(prelink_dir / 'kc_image.py'))['Image']
        _, fileoff = image(original).entries['com.apple.kernel']
        symbols = {va: names[0] for va, names in image(original, fileoff).symbols().items()}
        site, callee = patch['find_call'](original, symbols, '_arm_init', '_PE_init_platform', 1)
        stage, delay = 4, PLATFORM_INIT_DELAY
        if arm_init or kc_header or arm_init_prologue or arm_init_fixup:
            if word(kernel, site) != word(original, site):
                raise ValueError('The first platform-init call must remain unchanged')
            arm_init_entry, _ = patch['function_range'](symbols, '_arm_init')
            if arm_init:
                site = arm_init_entry
            elif kc_header:
                if word(kernel, arm_init_entry) != word(original, arm_init_entry):
                    raise ValueError('The arm_init entry must remain unchanged')
                site, _ = patch['find_call'](original, symbols, '_arm_init', '_PE_set_kc_header', 1)
            else:
                selector, expected_word = (('_arm_init+0x548', 0xf9400043) if arm_init_fixup
                                           else ('_arm_init+0x40', 0xf0fdddf6))
                site = patch['function_reset_site'](symbols, selector)
                if word(original, site) != expected_word:
                    raise ValueError(f'The original checkpoint instruction changed at {selector}')
                if any(word(kernel, va) != word(original, va) for va in range(arm_init_entry, site, 4)):
                    raise ValueError('Instructions before the arm_init checkpoint must remain unchanged')
                kc_call, _ = patch['find_call'](original, symbols, '_arm_init', '_PE_set_kc_header', 1)
                if word(kernel, kc_call) != word(original, kc_call):
                    raise ValueError('The KC-header call must remain unchanged')
    delta = entry - patch['ENTRY_VA']
    for number, hook in ((1, entry), (2, mmu), (stage, site)):
        cave = patch['CAVES'][number] + delta
        if word(kernel, hook) != patch['branch'](hook, cave):
            raise ValueError(f'Wrong branch target for stage {number}')
    timer = patch['file_offset'](cave)
    if platform_init_before or arm_init or kc_header or arm_init_prologue or arm_init_fixup:
        expected = (0x52800120, 0x72b08000, 0xaa1f03e1, 0xaa1f03e2,
                    0xaa1f03e3, 0xd4000003, 0xd503205f, 0x17ffffff)
        if struct.unpack_from('<8I', kernel, timer) != expected:
            checkpoint = 'KC header' if kc_header else ('arm_init entry' if arm_init else 'before-call')
            if arm_init_prologue:
                checkpoint = 'after-arm-init-prologue'
            if arm_init_fixup:
                checkpoint = 'before-first-fixup'
            raise ValueError(f'Wrong reset instructions for the {checkpoint} checkpoint')
        if arm_init_fixup:
            return {'arm_init_fixup_va': hex(site), 'reset_delay_seconds': 0,
                    'checkpoint': 'before-first-fixup'}
        if arm_init_prologue:
            return {'arm_init_prologue_va': hex(site), 'reset_delay_seconds': 0,
                    'checkpoint': 'after-arm-init-prologue'}
        if kc_header:
            return {'kc_header_call_va': hex(site), 'reset_delay_seconds': 0,
                    'checkpoint': 'before-kc-header'}
        if arm_init:
            return {'arm_init_va': hex(site), 'reset_delay_seconds': 0,
                    'checkpoint': 'arm-init-entry'}
        return {'platform_init_call_va': hex(site), 'reset_delay_seconds': 0,
                'checkpoint': 'before-call'}
    if platform_init:
        first = patch['branch'](cave, callee) | 0x80000000

    # Check the original callee (if any), counter loop, and final SYSTEM_RESET.
    words = struct.unpack_from('<16I', kernel, timer)
    expected = (first, 0xd53be021, 0x580001c2, 0x8b020022,
                0xd5033fdf, 0xd53be021, 0xeb02003f, 0x54ffffa3,
                0x52800120, 0x72b08000, 0xaa1f03e1, 0xaa1f03e2,
                0xaa1f03e3, 0xd4000003, 0xd503205f, 0x17ffffff)
    ticks = struct.unpack_from('<Q', kernel, timer + 64)[0]
    if words != expected or ticks != delay * patch['TIMEBASE']:
        raise ValueError('Wrong checkpoint delay or reset instructions')
    key = 'platform_init_call_va' if platform_init else 'post_mmu_va'
    return {key: hex(site), 'reset_delay_seconds': delay}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tested-config-boot', required=True, type=Path)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--entry-fill-payload', type=Path)
    inputs.add_argument('--early-console-payload', type=Path)
    inputs.add_argument('--post-mmu-payload', type=Path)
    parser.add_argument('--post-mmu-report', type=Path)
    parser.add_argument('--post-mmu-original-kernel', type=Path)
    parser.add_argument('--platform-init-prelink-dir', type=Path,
                        help='XnuPrelink Mach-O reader for checkpoints inside arm_init')
    checkpoint = parser.add_mutually_exclusive_group()
    checkpoint.add_argument('--platform-init-before', action='store_true',
                            help='Require the immediate reset before the platform-init call')
    checkpoint.add_argument('--arm-init', action='store_true',
                            help='Require the immediate reset at the arm_init entry')
    checkpoint.add_argument('--after-arm-init-prologue', action='store_true',
                            help='Require the immediate reset after the arm_init prologue')
    checkpoint.add_argument('--before-first-fixup', action='store_true',
                            help='Require the immediate reset before loading a chained pointer')
    checkpoint.add_argument('--before-kc-header', action='store_true',
                            help='Require the immediate reset before the kernel collection header call')
    parser.add_argument('--mkbootimg', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    if bool(args.post_mmu_payload) != bool(args.post_mmu_report and args.post_mmu_original_kernel):
        parser.error('Post-MMU payload, report and original kernel are required together')
    if args.platform_init_prelink_dir and not args.post_mmu_payload:
        parser.error('--platform-init-prelink-dir requires the three diagnostic build inputs')
    if args.platform_init_before and not args.platform_init_prelink_dir:
        parser.error('--platform-init-before requires --platform-init-prelink-dir')
    if args.arm_init and not args.platform_init_prelink_dir:
        parser.error('--arm-init requires --platform-init-prelink-dir')
    if args.after_arm_init_prologue and not args.platform_init_prelink_dir:
        parser.error('--after-arm-init-prologue requires --platform-init-prelink-dir')
    if args.before_first_fixup and not args.platform_init_prelink_dir:
        parser.error('--before-first-fixup requires --platform-init-prelink-dir')
    if args.before_kc_header and not args.platform_init_prelink_dir:
        parser.error('--before-kc-header requires --platform-init-prelink-dir')

    scripts = Path(__file__).resolve().parent
    transport = runpy.run_path(str(scripts / 'compose-m5-v0-transport.py'))
    fat32 = runpy.run_path(str(scripts / 'prepare-m5-entry-probe.py'))['Fat32']
    small_boot = args.tested_config_boot.read_bytes()
    if sha256(small_boot) != SMALL_BOOT_SHA256:
        raise SystemExit('Unexpected v0 configuration probe')
    page = transport['PAGE_SIZE']
    kernel_len = struct.unpack_from('<I', small_boot, 8)[0]
    kernel = small_boot[page:page + kernel_len]
    if sha256(kernel) != transport['EXPECTED_KERNEL_SHA256']:
        raise SystemExit('The v0 candidate must use the same UEFI as the configuration probe')

    if args.post_mmu_payload:
        source = args.post_mmu_payload
        build = json.loads(args.post_mmu_report.read_text(encoding='utf-8'))
        source_hash = build['payload_sha256']
        name, title = (('platform-init', PLATFORM_INIT_TITLE) if args.platform_init_prelink_dir
                       else ('post-mmu', POST_MMU_TITLE))
        if args.platform_init_before:
            name, title = 'platform-init-before', PLATFORM_INIT_BEFORE_TITLE
        if args.arm_init:
            name, title = 'arm-init', ARM_INIT_TITLE
        if args.after_arm_init_prologue:
            name, title = 'after-arm-init-prologue', ARM_INIT_PROLOGUE_TITLE
        if args.before_first_fixup:
            name, title = 'before-first-fixup', ARM_INIT_FIXUP_TITLE
        if args.before_kc_header:
            name, title = 'before-kc-header', KC_HEADER_TITLE
    elif args.early_console_payload:
        source = args.early_console_payload
        source_hash = CONSOLE_PAYLOAD_SHA256
        name = 'early-console'
        title = 'M5 V0 RAM XNU early console'
        storage_args = STORAGE_ARGS
    else:
        source = args.entry_fill_payload
        source_hash = PAYLOAD_SHA256
        name = 'entry-fill'
        title = 'M5 V0 RAM XNU entry probe'
        storage_args = {}
    fat = fat32(source)
    if sha256(fat.data) != source_hash:
        raise SystemExit(f'Unexpected {name} FAT payload')
    original_config = fat.read_file(CONFIG_PATH)
    menu_title = PLATFORM_INIT_BEFORE_MENU if args.platform_init_before else title
    config = (post_mmu_config(original_config, title, menu_title) if args.post_mmu_payload
              else with_probe_menu(original_config, title, storage_args))
    fat.write_file(CONFIG_PATH, config)
    if args.post_mmu_payload:
        original = args.post_mmu_original_kernel.read_bytes()
        macho_path = 'EFI/UniXNU/Payloads/kernel.macho'
        macho = fat.read_file(macho_path)
        metadata = fat.read_file(macho_path + '.crypto-hmac.json')
        if sha256(original) != build['kernel_sha256']:
            raise SystemExit('Original kernel does not match the payload build report')
        if sha256(macho) != build['payload_kernel_sha256'] or json.loads(metadata)['kernel_sha256'] != sha256(macho):
            raise SystemExit('Post-MMU kernel does not match the build report or POST HMAC metadata')
        probe_report = verify_post_mmu_probe(original, macho, bool(args.platform_init_prelink_dir),
                                             args.platform_init_prelink_dir, args.platform_init_before,
                                             args.arm_init, args.before_kc_header,
                                             args.after_arm_init_prologue, args.before_first_fixup)

    args.output_dir.mkdir(parents=True, exist_ok=False)
    kernel_path = args.output_dir / 'uefi-kernel.bin'
    payload_path = args.output_dir / f'muyu-m5-{name}-v0-payload.img'
    output_path = args.output_dir / f'muyu-m5-{name}-v0.img'
    kernel_path.write_bytes(kernel)
    payload_path.write_bytes(fat.data)
    readback = fat32(payload_path)
    if readback.read_file(CONFIG_PATH) != config:
        raise SystemExit('The modified configuration failed FAT readback')

    subprocess.run([
        sys.executable, str(args.mkbootimg), '--header_version', '0', '--base', '0',
        '--pagesize', str(page), '--kernel_offset', hex(transport['KERNEL_ADDRESS']),
        '--tags_offset', hex(transport['TAGS_ADDRESS']),
        '--ramdisk_offset', hex(transport['RAMDISK_ADDRESS']),
        '--kernel', str(kernel_path), '--ramdisk', str(payload_path), '-o', str(output_path),
    ], check=True)

    if args.early_console_payload or args.post_mmu_payload:
        verify_v0 = runpy.run_path(str(scripts / 'verify-m5-entry-probe.py'))['verify_boot_v0']
        image = output_path.read_bytes()
        verify_v0(image, readback.data)
        macho_path = 'EFI/UniXNU/Payloads/kernel.macho'
        macho = readback.read_file(macho_path)
        kernel_digest = sha256(macho)
        metadata = readback.read_file(macho_path + '.crypto-hmac.json')
        expected_digest = build['payload_kernel_sha256'] if args.post_mmu_payload else CONSOLE_KERNEL_SHA256
        if kernel_digest != expected_digest or json.loads(metadata)['kernel_sha256'] != kernel_digest:
            raise SystemExit('The kernel or POST HMAC metadata does not match the source')
        entry_report = {
            'boot_bytes': len(image),
            'boot_sha256': sha256(image),
            'payload_sha256': sha256(readback.data),
            'embedded_kernel_sha256': kernel_digest,
            'post_hmac_metadata_sha256': sha256(metadata),
        }
        if args.post_mmu_payload:
            entry_report.update(probe_report)
    else:
        entry_report = json.loads(subprocess.check_output([
            sys.executable, '-B', str(scripts / 'verify-m5-entry-probe.py'),
            '--payload', str(payload_path), '--boot', str(output_path), '--probe', 'fill',
        ]))
    adt_report = subprocess.check_output([
        sys.executable, '-B', str(scripts / 'verify-m5-adt.py'), '--payload', str(payload_path),
    ])
    (args.output_dir / 'verify-adt.json').write_bytes(adt_report)
    report = {
        'status': 'offline-pass',
        'menu_title': menu_title,
        'config_boot_sha256': SMALL_BOOT_SHA256,
        'uefi_kernel_sha256': sha256(kernel),
        'source_payload_sha256': source_hash,
        'entry_probe': entry_report,
        'boot_path': output_path.resolve().as_posix(),
        'device_tested': False,
    }
    rendered = json.dumps(report, indent=2) + '\n'
    (args.output_dir / 'compose-report.json').write_text(rendered, encoding='ascii')
    print(rendered, end='')


if __name__ == '__main__':
    main()
