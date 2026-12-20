#!/usr/bin/env python3
"""Build the minimal BacklightMode AppSync adapter used by the Muyu 24A446 image.

The stock backboardd's Foundation dependency is renamed to
/usr/lib/UniXNUAppSync.dylib.  That dylib re-exports Foundation and carries BacklightMode.m (from the
UniXNU AppSync source) plus UkeBrightnessTransactions.m, which switches
CoreBrightness from its unsupported frame-synchronous brightness path to
the ordinary direct transaction path. The full AppSync app-installation
service is not needed and is not built here.

The generated owner-trust module records the library as category 0 and the
system service backboardd as category 5.  Category 0 causes backboardd to
crash-loop on 24A446; category 5 is the Uke AppSync service setting.

The optional --wallpaper and --wallpaper-floating overlays (generated with
UniXNU scripts/make-wallpaper-overlay.py) are added after AppSync as the
top-level addon directories wallpaper/ and wallpaper-floating/ used by the
native_gpu_addon wallpaper mounts.

Inputs are the 24A446 OS root (for the stock backboardd), the base icon addon
and its owner trust.  Outputs default to the gitignored build/ directory.
"""
import argparse
import hashlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

PIN = 'fbba7fd2925990dd859b24629ecab5cdbf6f2fac8c1c357ec0f9e412ded75559'
DYLIB = '/usr/lib/UniXNUAppSync.dylib'
DYLIB_ID = 'org.unixnu.backlight'
ROOT = Path(__file__).resolve().parents[1]


def run(*args, **kw):
    return subprocess.run([str(a) for a in args], check=True, **kw)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def details(path):
    result = subprocess.run(['codesign', '-d', '--verbose=4', str(path)], capture_output=True, text=True).stderr
    out = {}
    for key, field in (('cdhash', 'CDHash'), ('identifier', 'Identifier')):
        match = re.search(r'^' + field + r'=(.+)$', result, re.M)
        if not match:
            raise SystemExit(f'no {field} in codesign output for {path}')
        out[key] = match.group(1)
    return out


def entitlements(path):
    return subprocess.run(['codesign', '-d', '--entitlements', ':-', str(path)], capture_output=True, text=True).stdout


def sign_library(path):
    run('codesign', '--force', '--sign', '-', '--pagesize', '4096', '--digest-algorithm', 'sha256',
        '--identifier', DYLIB_ID, path)
    run('codesign', '--verify', '--strict', path)


def sign_service(path):
    run('codesign', '--force', '--sign', '-', '--pagesize', '4096', '--digest-algorithm', 'sha256',
        '--preserve-metadata=identifier,entitlements,flags', path)
    run('codesign', '--verify', '--strict', path)


def append_owner_module(base, cdhashes):
    data = base.read_bytes()
    count = struct.unpack_from('<I', data)[0]
    starts = list(struct.unpack_from(f'<{count}I', data, 4)) + [len(data)]
    modules = [data[starts[i]:starts[i + 1]] for i in range(count)]
    entries = {bytes.fromhex(cdhash): flags for cdhash, flags in cdhashes.items()}
    identity = uuid.uuid5(uuid.NAMESPACE_URL, 'org.muyu.backlight:' + ''.join(h.hex() for h in sorted(entries))).bytes
    owner = struct.pack('<I16sI', 2, identity, len(entries)) + b''.join(h + entries[h] for h in sorted(entries))
    modules.append(owner)
    cursor, offsets = 4 + 4 * len(modules), []
    for module in modules:
        offsets.append(cursor)
        cursor += len(module)
    return struct.pack(f'<{len(modules) + 1}I', len(modules), *offsets) + b''.join(modules)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--os-root', type=Path, required=True, help='mounted 24A446 OS root containing usr/libexec/backboardd')
    parser.add_argument('--core', type=Path, default=ROOT.parent / 'UniXNU', help='UniXNU checkout (scripts/appsync)')
    parser.add_argument('--base-addon', type=Path, default=ROOT / 'build/gpuaddon-icon-gm131.bin')
    parser.add_argument('--base-trust', type=Path, default=ROOT / 'build/owner-trust-icon-gm131.bundle')
    parser.add_argument('--out-addon', type=Path, default=ROOT / 'build/gpuaddon-icon-backlight.bin')
    parser.add_argument('--out-trust', type=Path, default=ROOT / 'build/owner-trust-icon-backlight.bundle')
    parser.add_argument('--wallpaper', type=Path, default=None,
                        help='iPadOS 27 1032w background wallpaper overlay directory')
    parser.add_argument('--wallpaper-floating', type=Path, default=None,
                        help='iPadOS 27 1032w floating wallpaper overlay directory')
    args = parser.parse_args()

    core = args.core.resolve()
    backboardd = args.os_root / 'usr/libexec/backboardd'
    backlight_mode = core / 'scripts/appsync/BacklightMode.m'
    brightness_transactions = ROOT / 'scripts/appsync/UkeBrightnessTransactions.m'
    for path, what in ((backboardd, 'stock backboardd'), (backlight_mode, 'BacklightMode.m'),
                       (brightness_transactions, 'UkeBrightnessTransactions.m'),
                       (args.base_addon, 'base addon'), (args.base_trust, 'base trust')):
        if not path.is_file():
            raise SystemExit(f'missing {what}: {path}')
    for path, what in ((args.wallpaper, 'background wallpaper overlay'),
                       (args.wallpaper_floating, 'floating wallpaper overlay')):
        if path is not None and not path.is_dir():
            raise SystemExit(f'missing {what}: {path}')
    if sha(backboardd) != PIN:
        raise SystemExit('stock backboardd does not match the 24A446 pin')

    sys.path.insert(0, str(core / 'scripts/appsync'))
    from macho import add_dylib

    with tempfile.TemporaryDirectory(prefix='muyu-backlight-appsync-') as temporary:
        work = Path(temporary)
        staging = work / 'appsync'
        (staging / 'lib').mkdir(parents=True)
        (staging / 'libexec').mkdir(parents=True)
        dylib = staging / 'lib/UniXNUAppSync.dylib'
        sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()
        run('xcrun', 'clang', '-target', 'arm64e-apple-ios27.0', '-isysroot', sdk, '-fobjc-arc', '-fblocks', '-O2',
            '-Wall', '-Wextra', '-Werror', '-dynamiclib', '-install_name', DYLIB,
            '-Wl,-reexport_framework,Foundation', '-Wl,-compatibility_version,3000',
            '-Wl,-current_version,5027.0.69', '-framework', 'Foundation', '-o', dylib,
            backlight_mode, brightness_transactions)
        sign_library(dylib)

        stock = backboardd.read_bytes()
        patched = add_dylib(stock, DYLIB, PIN)
        target = staging / 'libexec/backboardd'
        target.write_bytes(patched)
        target.chmod(0o755)
        before_id, before_ent = details(backboardd)['identifier'], entitlements(backboardd)
        sign_service(target)
        if details(target)['identifier'] != before_id or entitlements(target) != before_ent:
            raise SystemExit('backboardd identifier or entitlements changed after signing')

        sys.path.insert(0, str(core / 'scripts'))
        run(sys.executable, core / 'scripts/addon-add-dir.py', args.base_addon, args.out_addon,
            'appsync', staging)
        for prefix, folder in (('wallpaper', args.wallpaper),
                               ('wallpaper-floating', args.wallpaper_floating)):
            if folder is None:
                continue
            staged_addon = work / f'addon-{prefix}.bin'
            run(sys.executable, core / 'scripts/addon-add-dir.py', args.out_addon,
                staged_addon, prefix, folder)
            args.out_addon.write_bytes(staged_addon.read_bytes())
        dylib_cdhash, service_cdhash = details(dylib)['cdhash'], details(target)['cdhash']
        dylib_sha, service_sha = sha(dylib), sha(target)
        trust = append_owner_module(args.base_trust, {
            dylib_cdhash: bytes([2, 0, 0, 0]),
            service_cdhash: bytes([2, 0, 5, 0]),
        })
        args.out_trust.parent.mkdir(parents=True, exist_ok=True)
        args.out_trust.write_bytes(trust)

    print('library', dylib_cdhash, 'sha256', dylib_sha)
    print('service', service_cdhash, 'sha256', service_sha)
    print('addon', args.out_addon, 'sha256', sha(args.out_addon))
    print('trust', args.out_trust, 'sha256', sha(args.out_trust))


if __name__ == '__main__':
    main()
