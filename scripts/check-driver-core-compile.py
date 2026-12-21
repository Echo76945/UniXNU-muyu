#!/usr/bin/env python3
"""Cross-compile standalone driver cores using the iPhoneOS SDK."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess


ROOT = Path(__file__).resolve().parents[1]
CORES = {
    'touch': {
        'sources': ['drivers/ShengNovatekTouch/NvtProtocol.c',
                    'drivers/ShengNovatekTouch/NvtTouchCore.c'],
        'headers': ['drivers/ShengNovatekTouch/NvtProtocol.h',
                    'drivers/ShengNovatekTouch/NvtTouchCore.h'],
        'exports': ['_nvt_identify', '_nvt_read_points', '_nvt_touch_process'],
    },
    'usb-i2c': {
        'sources': ['package/GeniI2c.c'],
        'headers': ['package/GeniI2c.h'],
        'exports': ['_geni_i2c_prepare', '_geni_i2c_poll', '_geni_i2c_timeout'],
    },
    'gpu-rpmh': {
        'sources': ['package/MuyuRpmhRsc.c'],
        'headers': ['package/MuyuRpmhRsc.h'],
        'exports': ['_MuyuRpmhRscArcsParse', '_MuyuRpmhRscVoteGx'],
    },
}


def run(command):
    result = subprocess.run([str(part) for part in command], check=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, timeout=180)
    if result.stdout:
        print(result.stdout, end='', flush=True)
    return result.stdout


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def audit_object(path):
    data = path.read_bytes()
    magic, cpu, subtype, kind, count, command_bytes = struct.unpack_from('<6I', data)
    if (magic, cpu, subtype & 0xffffff, kind) != (0xfeedfacf, 0x100000c, 2, 1):
        raise ValueError(f'{path.name}: expected arm64e MH_OBJECT')
    offset = 32
    limit = offset + command_bytes
    if limit > len(data):
        raise ValueError(f'{path.name}: truncated load commands')
    deployment = []
    for _ in range(count):
        if offset + 8 > limit:
            raise ValueError(f'{path.name}: truncated load command')
        command, length = struct.unpack_from('<2I', data, offset)
        if length < 8 or offset + length > limit:
            raise ValueError(f'{path.name}: invalid load command size')
        if command == 0x32:
            if length < 24:
                raise ValueError(f'{path.name}: truncated deployment command')
            deployment.append(struct.unpack_from('<2I', data, offset + 8))
        offset += length
    if offset != limit or deployment != [(2, 27 << 16)]:
        raise ValueError(f'{path.name}: expected iOS 27.0 deployment')
    return {'architecture': 'arm64e', 'platform': 'ios', 'minimum_os': '27.0',
            'sha256': sha(path)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    report_path = output / 'report.json'
    report = {'passed': False, 'kernel_headers_checked': False,
              'full_drivers_compiled': False, 'device_tested': False,
              'scope': 'standalone touch cores, USB auxiliary I2C, GPU RPMh voter',
              'cores': {}}
    report_path.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    sdk = run(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path']).strip()
    report['compiler'] = run(['xcrun', 'clang', '--version']).strip()
    report['sdk_version'] = run(['xcrun', '--sdk', 'iphoneos', '--show-sdk-version']).strip()
    report['device_revision'] = run(['git', '-C', ROOT, 'rev-parse', 'HEAD']).strip()
    flags = ['-target', 'arm64e-apple-ios27.0', '-isysroot', sdk, '-std=c11',
             '-O2', '-Wall', '-Wextra', '-Werror', '-ffreestanding',
             '-mgeneral-regs-only']
    for name, core in CORES.items():
        objects = []
        object_records = {}
        for source_name in core['sources']:
            source = ROOT / source_name
            target = output / (source.stem + '.o')
            run(['xcrun', 'clang', *flags, '-c', source, '-o', target])
            object_records[target.name] = audit_object(target)
            objects.append(target)
        archive = output / f'lib{name}.a'
        # libtool recreates the archive, preventing stale members on a rerun.
        run(['xcrun', 'libtool', '-static', '-o', archive, *objects])
        members = [member for member in run(['xcrun', 'ar', 't', archive]).splitlines()
                   if member != '__.SYMDEF SORTED']
        if members != [path.name for path in objects]:
            raise ValueError(f'{name}: unexpected archive members {members}')
        definitions = run(['xcrun', 'nm', '-gU', archive])
        symbols = {line.split()[-1] for line in definitions.splitlines()
                   if len(line.split()) == 3 and line.split()[1] == 'T'}
        missing = set(core['exports']) - symbols
        if missing:
            raise ValueError(f'{name}: missing exports {sorted(missing)}')
        report['cores'][name] = {
            'inputs': {path: sha(ROOT / path) for path in core['sources'] + core['headers']},
            'objects': object_records, 'archive': archive.name,
            'archive_sha256': sha(archive), 'members': members,
            'required_exports': core['exports'],
        }
    report['passed'] = True
    report['compile_flags'] = flags
    report_path.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print('PASS: three standalone driver-core archives, arm64e/iOS 27.0')


if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError as error:
        print(error.stdout or '', flush=True)
        raise SystemExit(error.returncode)
