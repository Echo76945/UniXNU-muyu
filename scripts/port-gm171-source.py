#!/usr/bin/env python3
"""Import the GM171 board integration into an existing Muyu device checkout."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil


ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    source = args.source.resolve()
    if source == ROOT or not (source / 'configs/muyu-gpu_defconfig').is_file():
        parser.error('source must be the extracted GM171 device tree')
    if args.report.exists():
        parser.error('report already exists')

    paths = [Path(name) for name in ('board.toml', 'feeds.toml', 'unixnu.lock',
                                    'configs/muyu-gpu_defconfig')]
    for folder in ('package', 'patches/xnu-27', 'patches/adreno740'):
        paths.extend(path.relative_to(source) for path in sorted((source / folder).rglob('*'))
                     if path.is_file())
    paths.extend(Path('patches/uefi') / name for name in ('muyu-gpu-gmu-pool.patch',))
    scripts = (
        'build-adreno740-kits.py', 'build-arm-driver.py', 'build-boot-log.py',
        'build-muyu-gop-legacy-27.py', 'prepare-muyu-gmu.py', 'make-muyu-gpu27-inputs.py',
        'make-muyu-adt.py', 'muyu_gop_touch_trace.py', 'verify-muyu-logo-kernel.py',
        'test-muyu-gop-touch-trace.py', 'test-muyu-touch27-kernel-verifier.py',
        'test-muyu-touch27-latency.cpp', 'test-muyu-touch27.cpp',
        'test-muyu-s0-window.cpp', 'usb-xdci-24A446.json', 'usb-xhci-24A446.json',
        'build-backlight-appsync.py', 'build-icon-service-cache.py',
        'check-icon-service-cache.py',
    )
    paths.extend(Path('scripts') / name for name in scripts)
    for folder in ('scripts/data', 'scripts/appsync'):
        paths.extend(path.relative_to(source) for path in sorted((source / folder).rglob('*'))
                     if path.is_file())
    paths = sorted(set(paths))
    if any(not (source / path).is_file() for path in paths):
        raise ValueError('GM171 integration input is incomplete')

    changes = []
    for relative in paths:
        incoming = source / relative
        target = ROOT / relative
        new_hash = digest(incoming)
        old_hash = digest(target) if target.is_file() else None
        if new_hash == old_hash:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(incoming, target)
        if digest(target) != new_hash:
            raise ValueError(f'import readback failed: {relative}')
        changes.append({'path': relative.as_posix(), 'before': old_hash,
                        'imported_sha256': new_hash})
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps({
        'source_revision': '4741be21bfe8a017335a471d489b83e3c3cb572a',
        'destination': str(ROOT), 'files': changes,
        'external_driver_repositories_included': False,
        'kernel_rebuilt': False,
    }, indent=2) + '\n', encoding='utf-8')
    print(f'Imported {len(changes)} changed board integration files')


if __name__ == '__main__':
    main()
