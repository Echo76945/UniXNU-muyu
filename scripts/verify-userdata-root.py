#!/usr/bin/env python3
"""Stream-check a SHNGROOT Android sparse image before flashing userdata."""

import argparse
import hashlib
import json
from pathlib import Path
import runpy
import struct
import uuid
import zlib


BLOCK = 4096
BUFFER = 8 << 20
ROOT_UUID = '2f8e6eed-68d5-4261-b8a3-12571baa2dd4'


def read_exact(stream, size):
    data = stream.read(size)
    if len(data) != size:
        raise ValueError('Truncated sparse image')
    return data


def manifest(data):
    if len(data) != BLOCK or data[:8] != b'SHNGROOT':
        raise ValueError('Missing root manifest')
    version, count, size = struct.unpack_from('<IIQ', data, 8)
    if version != 2 or count != 4 or size % BLOCK:
        raise ValueError('Expected the 24A446 version-2 root layout')
    if hashlib.sha256(data[:4064]).digest() != data[4064:]:
        raise ValueError('Root manifest checksum mismatch')
    entries = []
    end = BLOCK
    for index in range(count):
        name, offset, length, block_size, flags, digest = struct.unpack_from(
            '<32sQQII32s', data, 24 + 128 * index)
        name = name.split(b'\0')[0].decode('ascii')
        if offset < end or offset % BLOCK or length <= 0 or length % BLOCK or offset + length > size:
            raise ValueError('Root windows overlap or exceed the image')
        if (block_size, flags) != ((4096, 3) if name.endswith('.vroot') else (512, 1)):
            raise ValueError('Unexpected root window attributes')
        entries.append(dict(name=name, offset=offset, size=length, sha256=digest.hex(),
                            digest=hashlib.sha256(), container=None, volumes={}))
        end = offset + length
    if [entry['name'] for entry in entries] != ['OS', 'SystemOS', 'OS.vroot', 'SystemOS.vroot']:
        raise ValueError('Unexpected root windows')
    return size, entries


def inspect_apfs(entry, relative, data, validator):
    if entry['name'].endswith('.vroot'):
        return
    if relative == 0:
        block = data[:BLOCK]
        if block[32:36] != b'NXSB' or not validator['fletcher64'](block):
            raise ValueError('Root window has no valid APFS container')
        block_size, count = struct.unpack_from('<IQ', block, 36)
        if block_size != BLOCK or block_size * count != entry['size']:
            raise ValueError('APFS container size differs from its root window')
        max_fs = struct.unpack_from('<I', block, 180)[0]
        if max_fs > 100:
            raise ValueError('Unsupported APFS volume table size')
        entry['container'] = dict(
            uuid=str(uuid.UUID(bytes=block[72:88])), xid=struct.unpack_from('<Q', block, 16)[0],
            fs_oids=[oid for oid in struct.unpack_from('<' + 'Q' * max_fs, block, 184) if oid])
    cursor = 0
    while True:
        found = data.find(b'APSB', cursor)
        if found < 0:
            return
        cursor = found + 1
        if (relative + found) % BLOCK != 32:
            continue
        block = data[found - 32:found - 32 + BLOCK]
        if len(block) != BLOCK or not validator['fletcher64'](block):
            continue
        oid, xid, kind = struct.unpack_from('<QQI', block, 8)
        container = entry['container']
        if kind & 0xffff != 13 or oid not in container['fs_oids'] or xid > container['xid']:
            continue
        previous = entry['volumes'].get(oid)
        if previous is None or xid > previous['xid']:
            entry['volumes'][oid] = dict(
                oid=oid, xid=xid, block=(relative + found - 32) // BLOCK,
                uuid=str(uuid.UUID(bytes=block[240:256])),
                name=block[704:960].split(b'\0')[0].decode('utf-8', 'replace'),
                role=struct.unpack_from('<H', block, 964)[0])


def verify(path, expected_sha256, expected_raw_sha256):
    validator = runpy.run_path(str(Path(__file__).with_name('inspect-apfs-image.py')))
    physical = hashlib.sha256()
    logical = hashlib.sha256()
    crc = 0
    entries = None
    position = 0
    last_progress = 0
    with path.open('rb') as stream:
        header = read_exact(stream, 28)
        physical.update(header)
        magic, major, minor, header_size, chunk_header, block_size, blocks, chunks, checksum = \
            struct.unpack('<IHHHHIIII', header)
        if (magic, major, minor, header_size, chunk_header, block_size) != (0xed26ff3a, 1, 0, 28, 12, BLOCK):
            raise ValueError('Unsupported Android sparse header')
        logical_size = blocks * BLOCK
        for index in range(chunks):
            chunk = read_exact(stream, 12)
            physical.update(chunk)
            kind, reserved, count, total = struct.unpack('<HHII', chunk)
            length = count * BLOCK
            if reserved or position + length > logical_size:
                raise ValueError('Invalid sparse chunk bounds')
            if kind == 0xcac4:
                payload = read_exact(stream, 4)
                physical.update(payload)
                if count or total != 16 or struct.unpack('<I', payload)[0] != crc:
                    raise ValueError('Sparse CRC chunk mismatch')
                continue
            if kind not in (0xcac1, 0xcac2, 0xcac3) or not count:
                raise ValueError('Unsupported sparse chunk')
            expected_total = 12 + (length if kind == 0xcac1 else 4 if kind == 0xcac2 else 0)
            if total != expected_total:
                raise ValueError('Sparse chunk payload length mismatch')
            pattern = bytes(4)
            if kind == 0xcac2:
                pattern = read_exact(stream, 4)
                physical.update(pattern)
            remaining = length
            while remaining:
                take = min(BUFFER, remaining)
                data = read_exact(stream, take) if kind == 0xcac1 else pattern * (take // 4)
                if kind == 0xcac1:
                    physical.update(data)
                if entries is None:
                    image_size, entries = manifest(data[:BLOCK])
                    if image_size != logical_size:
                        raise ValueError('Sparse size differs from root manifest')
                logical.update(data)
                crc = zlib.crc32(data, crc)
                for entry in entries:
                    low = max(position, entry['offset'])
                    high = min(position + take, entry['offset'] + entry['size'])
                    if low < high:
                        piece = data[low - position:high - position]
                        entry['digest'].update(piece)
                        inspect_apfs(entry, low - entry['offset'], piece, validator)
                position += take
                remaining -= take
                if position - last_progress >= 1 << 30:
                    print(f'Verified {position / (1 << 30):.1f} GiB / {logical_size / (1 << 30):.2f} GiB', flush=True)
                    last_progress = position
        if position != logical_size or stream.read(1) or (checksum and checksum != crc):
            raise ValueError('Sparse length or final checksum mismatch')
    if physical.hexdigest() != expected_sha256 or logical.hexdigest() != expected_raw_sha256:
        raise ValueError('Sparse file or decoded raw image SHA-256 mismatch')
    for entry in entries:
        if entry.pop('digest').hexdigest() != entry['sha256']:
            raise ValueError(f"{entry['name']} content checksum mismatch")
        entry['content_verified'] = True
        entry['volumes'] = list(entry['volumes'].values())
        if entry['container'] and {volume['oid'] for volume in entry['volumes']} != set(entry['container']['fs_oids']):
            raise ValueError('APFS volume identity was not found')
    if ROOT_UUID not in {volume['uuid'] for volume in entries[0]['volumes']}:
        raise ValueError('APFS root volume differs from the boot root-matching UUID')
    pages = (8 << 30) // BLOCK
    store_bytes = (1 + (pages + 32767) // 32768 + pages) * BLOCK
    return dict(path=str(path.resolve()), file_bytes=path.stat().st_size,
                sparse_sha256=physical.hexdigest(), raw_sha256=logical.hexdigest(),
                raw_bytes=logical_size, entries=entries, flash_partition='userdata',
                data_seed_bytes=8 << 30, persistent_store_bytes=store_bytes,
                tail_reserve_bytes=1 << 30, root_guard_bytes=4 << 20,
                minimum_userdata_bytes=logical_size + store_bytes + (1 << 30) + (4 << 20),
                device_partition_size_verified=False, device_flash_verified=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sparse', type=Path, required=True)
    parser.add_argument('--expected-sha256', required=True)
    parser.add_argument('--expected-raw-sha256', required=True)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    if args.report.exists():
        parser.error('Report already exists')
    report = verify(args.sparse, args.expected_sha256, args.expected_raw_sha256)
    args.report.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
