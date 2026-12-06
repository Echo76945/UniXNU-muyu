#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
# Uses the signed table procedure documented by UniXNU-vermeer.
"""Build the 24A446 SHNGROOT image with both authenticated block tables."""

import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import tempfile


DEVICE = Path(__file__).resolve().parents[1]
PROFILE = 'ipados-27.0.1-24A446'
BLOCK = 4096
WINDOWS = ('OS', 'SystemOS')
ENTRY = struct.Struct('<32sQQII32s40s')


def write_table(label, blocks, header, size, target):
    if len(header) != 544 or struct.unpack_from('<8s4I', header) != (b'VROOT01\0', 1, 160, BLOCK, 0):
        raise ValueError(f'{label}: unexpected signed root policy format')
    expected_size, count = struct.unpack_from('<2Q', header, 24)
    if size != expected_size or size != count * BLOCK:
        raise ValueError(f'{label}: disk size differs from the signed policy')

    image_hash = hashlib.sha256()
    table_hash = hashlib.sha256()
    seen = 0
    with target.open('xb') as stream, contextlib.closing(blocks):
        for chunk in blocks:
            if len(chunk) % BLOCK or seen + len(chunk) > size:
                raise ValueError(f'{label}: invalid disk read length')
            image_hash.update(chunk)
            hashes = b''.join(hashlib.sha256(chunk[i:i + BLOCK]).digest() for i in range(0, len(chunk), BLOCK))
            stream.write(hashes)
            table_hash.update(hashes)
            seen += len(chunk)
    if seen != size or image_hash.digest() != header[56:88] or table_hash.digest() != header[88:120]:
        raise ValueError(f'{label}: original disk bytes or the generated table differ from the signed policy')
    print(f'{label}: {count} verified blocks with SHA-256 {image_hash.hexdigest()}', flush=True)


def verify_image(image, report, policies):
    expected = (*WINDOWS, *(f'{name}.vroot' for name in WINDOWS))
    records = {}
    whole = hashlib.sha256()
    with image.open('rb') as stream:
        header = stream.read(BLOCK)
        magic, version, count, size = struct.unpack_from('<8sIIQ', header)
        if (magic, version, count, size) != (b'SHNGROOT', 2, len(expected), image.stat().st_size):
            raise ValueError('Root image manifest size or version mismatch')
        if hashlib.sha256(header[:4064]).digest() != header[4064:] or not (
                size == report['image_bytes'] and hashlib.sha256(header).hexdigest() == report['manifest_sha256']):
            raise ValueError('Root image manifest digest mismatch')
        whole.update(header)
        for index, name in enumerate(expected):
            encoded, offset, length, block, flags, digest, reserved = ENTRY.unpack_from(header, 24 + index * ENTRY.size)
            label, _, table = name.partition('.')
            signed = policies[label]
            window_bytes, blocks = struct.unpack_from('<2Q', signed, 24)
            expected_bytes, expected_digest = (blocks * 32, signed[88:120]) if table else (window_bytes, signed[56:88])
            if (encoded.rstrip(b'\0'), length, block, flags, digest, reserved) != (
                    name.encode(), expected_bytes, BLOCK if table else 512, 3 if table else 1, expected_digest, bytes(40)):
                raise ValueError(f'{name}: invalid manifest entry')
            if offset % (1 << 20) or not stream.tell() <= offset < offset + length <= size:
                raise ValueError(f'{name}: manifest entry outside the expected layout')
            region = hashlib.sha256()
            for end, hasher in ((offset, None), (offset + length, region)):
                while stream.tell() < end:
                    data = stream.read(min(8 << 20, end - stream.tell()))
                    if not data:
                        raise ValueError(f'{name}: incomplete root image')
                    whole.update(data)
                    if hasher:
                        hasher.update(data)
            if region.digest() != expected_digest:
                raise ValueError(f'{name}: root image bytes differ from the signed digest')
            records[name] = {'offset': offset, 'bytes': length, 'sha256': region.hexdigest()}
        for data in iter(lambda: stream.read(8 << 20), b''):
            whole.update(data)
    if whole.hexdigest() != report['image_sha256']:
        raise ValueError('Whole root image differs from UniXNU build report')
    return {'image_bytes': size, 'image_sha256': whole.hexdigest(), 'manifest_version': version,
            'entries': records, 'device_tested': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--unixnu', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--ipsw', help='Local IPSW or profile URL')
    parser.add_argument('--raw-dir', type=Path, help='Directory containing prepared OS.raw.dmg and SystemOS.raw.dmg')
    args = parser.parse_args()
    sys.path.insert(0, str(args.unixnu.resolve() / 'scripts'))
    from unixnu import userdata
    from unixnu.cli import parser as unixnu_parser
    from unixnu.config import Context
    from unixnu.ipsw import Ipsw

    cli = ['build', 'userdata', '-D', str(DEVICE), '--os', PROFILE, '--out', str(args.out.resolve())]
    if args.ipsw:
        cli.extend(('--ipsw', args.ipsw))
    ctx = Context(unixnu_parser().parse_args(cli))
    source = Ipsw(ctx)
    windows = ctx.board['userdata']['windows']
    if tuple(window['name'] for window in windows) != WINDOWS:
        raise ValueError('Unexpected Muyu root windows')
    if args.raw_dir:
        for name in WINDOWS:
            src = (args.raw_dir / f'{name}.raw.dmg').resolve(strict=True)
            dest = source.cache / src.name
            if not dest.exists() and src != dest.resolve():
                source.cache.mkdir(parents=True, exist_ok=True)
                os.link(src, dest)
    out, image, report = userdata.paths(ctx)
    out.mkdir(parents=True, exist_ok=True)
    policy_dir = DEVICE / 'scripts' / 'policies' / PROFILE
    policies = {name: (policy_dir / name / 'manifest.header.bin').read_bytes() for name in WINDOWS}
    with tempfile.TemporaryDirectory(prefix='root-tables-', dir=out) as tables:
        ctx.args.object = []
        # The pinned CLI uses ':' for a byte offset, so keep paths relative
        # to the build output on Windows where absolute paths contain ':'.
        build_dir = ctx.out_root
        original_dir = Path.cwd()
        for window in windows:
            name = window['name']
            dmg = source.disk_image(window['component'])
            size = userdata.image_size(dmg)
            table = Path(tables) / f'{name}.vroot'
            write_table(name, userdata.disk_blocks(dmg, size), policies[name], size, table)
            ctx.args.object.append(f'{table.name}={table.relative_to(build_dir)}')
        if not source.remote:
            ctx.args.ipsw = str(Path(source.spec).resolve())
        os.chdir(build_dir)
        try:
            userdata.build(ctx)
        finally:
            os.chdir(original_dir)
    verified = verify_image(image, json.loads(report.read_text()), policies)
    verification = out / 'muyu-root-verification.json'
    verification.write_text(json.dumps(verified, indent=2) + '\n', encoding='utf-8')
    print(f'Root image verified: {verification}')


if __name__ == '__main__':
    main()
