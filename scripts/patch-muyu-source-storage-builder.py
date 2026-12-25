#!/usr/bin/env python3
"""Adapt the pinned source-storage builder to the package134 core."""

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
if source.count(old) == 1:
    source = source.replace(old, new)
elif (
    "manifest.header.bin" not in source
    or "data[:544] if tables_in_userdata else data" not in source
):
    raise SystemExit('Pinned source-storage policy context changed')
old = "               device_source('SourceRootBinding.cpp'), boot_log_defaults,"
new = "               device_source('SourceRootBinding.cpp'), boot_log_defaults, device_source('BootLogStubs.c'),"
if source.count(old) == 1:
    source = source.replace(old, new)
elif (
    "device_source('BootLogStubs.c')" not in source
    or "source_storage_defaults" not in source
):
    raise SystemExit('Pinned source-storage source list changed')
old = """    groups = (
        ('boot-process-capture',
         ('BootProcessProbe.c', 'BootUiTraceProbe.c', 'BootProcessWorker.c')),
        ('diagnostic-export',
         ('BootDiagExport.c', 'BootLatencyTrace.h', 'BootLatencyFiles.h', 'TouchTrace.h')),
        ('wifi-firmware', ('WifiFirmware.c', 'WifiFirmware.h')),
        ('bluetooth-firmware', ('BluetoothFirmware.c', 'BluetoothFirmware.h')),
    )
"""
new = """    groups = []
    if find_device_source('LegacyDisplayProbe27.cpp', package_dirs, device, tree) is None:
        groups.append(
            ('boot-process-capture',
             ('BootProcessProbe.c', 'BootUiTraceProbe.c', 'BootProcessWorker.c')))
    groups.extend((
        ('diagnostic-export',
         ('BootDiagExport.c', 'BootLatencyTrace.h', 'BootLatencyFiles.h', 'TouchTrace.h')),
        ('wifi-firmware', ('WifiFirmware.c', 'WifiFirmware.h')),
        ('bluetooth-firmware', ('BluetoothFirmware.c', 'BluetoothFirmware.h')),
    ))
    groups = tuple(groups)
"""
legacy_old = "probes = ('BootProcessWorker.c',) if uke_log is not None else ('BootProcessProbe.c', 'BootUiTraceProbe.c', 'BootProcessWorker.c')"
legacy_new = "probes = ('BootProcessWorker.c',) if uke_log is not None or optional_source('LegacyDisplayProbe27.cpp') is not None else ('BootProcessProbe.c', 'BootUiTraceProbe.c', 'BootProcessWorker.c')"
if source.count(old) == 1:
    source = source.replace(old, new)
elif source.count(legacy_old) == 1:
    source = source.replace(legacy_old, legacy_new)
elif (
    "if find_device_source('LegacyDisplayProbe27.cpp'" not in source
    or "groups = tuple(groups)" not in source
):
    if "optional_source('LegacyDisplayProbe27.cpp')" not in source:
        raise SystemExit('Pinned source-storage probe ownership changed')
args.builder.write_text(source, encoding='utf-8')
print('Source-storage header-only input compatibility applied')
