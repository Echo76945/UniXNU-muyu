#!/usr/bin/env python3
"""Allow the pinned builder's existing header-only policy input mode."""

import argparse
from pathlib import Path


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('builder', type=Path)
args = parser.parse_args()
source = args.builder.read_text(encoding='utf-8')
old = """    required_policy_files = [
        policies / name / filename
        for name in ('OS', 'SystemOS')
        for filename in ('manifest.bin', 'trusted-key.bin', 'verification.json')
    ]
"""
new = """    required_policy_files = []
    for name in ('OS', 'SystemOS'):
        header = policies / name / 'manifest.header.bin'
        manifest = (header if os.environ.get('XNU_SOURCE_STORAGE_TABLES') == 'userdata'
                    and header.is_file() else policies / name / 'manifest.bin')
        required_policy_files.extend((manifest, policies / name / 'trusted-key.bin',
                                      policies / name / 'verification.json'))
"""
if source.count(old) != 1:
    raise SystemExit('Pinned source-storage builder context changed')
source = source.replace(old, new)
old = "               device_source('SourceRootBinding.cpp'), boot_log_defaults,"
new = "               device_source('SourceRootBinding.cpp'), boot_log_defaults, device_source('BootLogStubs.c'),"
if source.count(old) != 1:
    raise SystemExit('Pinned source-storage source list changed')
source = source.replace(old, new)
old = "probes = ('BootProcessWorker.c',) if uke_log is not None else ('BootProcessProbe.c', 'BootUiTraceProbe.c', 'BootProcessWorker.c')"
new = "probes = ('BootProcessWorker.c',) if uke_log is not None or optional_source('LegacyDisplayProbe27.cpp') is not None else ('BootProcessProbe.c', 'BootUiTraceProbe.c', 'BootProcessWorker.c')"
if source.count(old) != 1:
    raise SystemExit('Pinned source-storage probe ownership changed')
args.builder.write_text(source.replace(old, new), encoding='utf-8')
print('Source-storage header-only input compatibility applied')
