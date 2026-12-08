#!/usr/bin/env python3
"""Resolve 24A446 UI trace addresses from an unchanged SystemOS APFS image.

Requires dissect.apfs on the host. Reads only the index and needed chunks of
the local symbols file. No cache extraction or image mutation is required.
"""
import argparse
from functools import lru_cache
from pathlib import Path
import re
import struct


CACHE = '/System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64e'
NLIST = struct.Struct('<IBBHQ')
TEXT = struct.Struct('<16sQII')
ENTRY = struct.Struct('<QII')
SCREEN_DIGITS = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-_'
UI_COUNTERS = re.compile(r'UI([1-4]) t~([0-9]+)s accepted=([0-9]+) transferred=([0-9]+) retired=([0-9]+)')
UI_THREAD = re.compile(
    r'([BS]) p([0-9]+) T([0-9a-f]+) ([0-9a-f]+)/([0-9a-f]+) \+([0-9a-f]+) c([0-9]+)'
    r'((?: [0-9A-Za-z_?-]{1,8}){6}) !([0-9]+)'
)


def screen_address(token):
    if token == '?':
        return None
    value = 0
    for digit in token:
        value = value * 64 + SCREEN_DIGITS.index(digit)
    return value or None


def ui_history(lines):
    """Read a single, possibly partial, transcription of the UI history panel."""
    passes = []
    for number, source in enumerate(lines, 1):
        line = source.strip()
        if counters := UI_COUNTERS.fullmatch(line):
            sample, seconds, accepted, transferred, retired = map(int, counters.groups())
            if passes and (sample <= passes[-1][0] or seconds <= passes[-1][1]):
                raise ValueError(f'UI samples out of order on line {number}')
            passes.append((sample, seconds, accepted, transferred, retired, {}))
        elif thread := UI_THREAD.fullmatch(line):
            role, pid, tid, state, hint, slide, cpu, pcs, error = thread.groups()
            if not passes or role in passes[-1][-1]:
                raise ValueError(f'UI thread row without its sample or duplicate row on line {number}')
            passes[-1][-1][role] = (int(pid), int(tid, 16), int(state, 16), int(hint, 16), int(slide, 16),
                                  int(cpu), tuple(map(screen_address, pcs.split())), int(error))
        elif re.match(r'(?:UI[1-4]\b|[BS] p[0-9])', line):
            raise ValueError(f'Could not read UI history line {number}: {line}')
    if not passes:
        raise ValueError('No UI history samples found')
    return passes


def ui_history_report(volume, passes):
    # Avoid repeated reads of the cache index and symbol table across samples.
    addresses = sorted({pc - slide for *_, roles in passes for _, _, _, _, slide, _, pcs, _ in roles.values()
                        for pc in pcs if pc is not None and pc >= slide})
    symbols = {row[0]: row for row in resolve(volume, addresses)} if addresses else {}
    previous = {}
    for sample, seconds, accepted, transferred, retired, roles in passes:
        yield f'UI{sample} t~{seconds}s accepted={accepted} transferred={transferred} retired={retired}'
        for role, name in (('B', 'backboardd'), ('S', 'SpringBoard')):
            if role not in roles:
                yield f'  {name}: no thread row'
                continue
            pid, tid, state, hint, slide, cpu, pcs, error = roles[role]
            last = previous.get(role)
            cpu_change = ''
            if last and last[:2] == (pid, tid):
                cpu_change = (f' (+{cpu - last[2]}ms over ~{seconds - last[3]}s)' if cpu >= last[2]
                              else ' (counter decreased)')
            elif last:
                cpu_change = ' (PID or TID changed)'
            previous[role] = (pid, tid, cpu, seconds)
            yield (f'  {name} p{pid} T{tid:x} state={state:#x} hint={hint:#x} '
                   f'slide={slide:#x} cpu={cpu}ms{cpu_change} stack_error={error}')
            for label, pc in zip(('PC', 'LR', 'F1', 'F2', 'F3', 'F4'), pcs):
                if pc is not None:
                    unslid = pc - slide
                    yield f'    {label} {pc:#x}: {format_symbol(symbols.get(unslid, (unslid, None, None, None)))}'


def decode_zbm(source):
    """Read one APFS resource fork block, including a final unpaired token."""
    if source[:4] != b'ZBM\x09':
        raise ValueError('Unexpected LZBITMAP header')
    output = bytearray()
    pos = 4
    while pos + 6 <= len(source):
        size = int.from_bytes(source[pos:pos+3], 'little')
        remaining = int.from_bytes(source[pos+3:pos+6], 'little')
        if size < 6 or pos + size > len(source) or len(output) + remaining > 65536:
            raise ValueError('LZBITMAP block out of bounds')
        if (size, remaining) == (6, 0):
            return bytes(output)
        if not remaining:
            raise ValueError('Invalid LZBITMAP terminator')
        block = source[pos:pos+size]
        pos += size
        if size == remaining + 6:
            output.extend(block[6:])
            continue
        distances, bitmaps, tokens = (int.from_bytes(block[i:i+3], 'little') for i in (6, 9, 12))
        if not 15 <= distances <= bitmaps <= tokens <= size - 17:
            raise ValueError('Invalid LZBITMAP offsets')
        d, b, literal = distances, bitmaps, 15
        distance = 8
        last = None
        table = int.from_bytes(block[-17:], 'little')
        stream = iter(k for byte in block[tokens:-17] for k in (byte & 15, byte >> 4))
        for token in stream:
            count = 1
            if token == 15:
                if last is None:
                    raise ValueError('LZBITMAP repeat without a token')
                token, count = last, 3
                for repeat in stream:
                    count += repeat
                    if repeat != 15:
                        break
                else:
                    raise ValueError('Truncated LZBITMAP repeat')
            else:
                last = token
            for _ in range(count):
                if not remaining:
                    break
                if token < 3:
                    if b >= tokens:
                        raise ValueError('LZBITMAP exhausted bitmap data')
                    mask, mode = block[b], token
                    b += 1
                else:
                    entry = (table >> ((token - 3) * 10)) & 1023
                    mask, mode = entry & 255, entry >> 8
                if mode in (1, 2):
                    if d + mode > bitmaps:
                        raise ValueError('LZBITMAP exhausted distances')
                    distance = int.from_bytes(block[d:d+mode], 'little')
                    d += mode
                for j in range(min(8, remaining)):
                    if mask & (1 << j):
                        if literal >= distances:
                            raise ValueError('LZBITMAP exhausted literals')
                        output.append(block[literal])
                        literal += 1
                    else:
                        if not 0 < distance <= len(output):
                            raise ValueError('LZBITMAP invalid distance')
                        output.append(output[-distance])
                remaining -= min(8, remaining)
            if not remaining:
                break
        if remaining or (d, b, literal) != (bitmaps, tokens, distances):
            raise ValueError('Invalid LZBITMAP chunk length')
    raise ValueError('Missing LZBITMAP terminator')


def read_at(stream, offset, size):
    stream.seek(offset)
    data = stream.read(size)
    if len(data) != size:
        raise ValueError(f'Short read at {offset:#x}')
    return data


def resolve(volume, pcs):
    main = volume.get(CACHE).open()
    symbols = volume.get(CACHE + '.symbols').open()
    header = read_at(main, 0, 0x238)
    symhead = read_at(symbols, 0, 0x238)
    if header[:16] != b'dyld_v1  arm64e\0' or symhead[:16] != header[:16]:
        raise ValueError('Expected the arm64e SystemOS cache')
    if header[0x190:0x1a0] != symhead[0x58:0x68]:
        raise ValueError('Symbols UUID does not match the main cache')
    region = struct.unpack_from('<Q', header, 0xe0)[0]
    textoff, count = struct.unpack_from('<2Q', header, 0x88)
    if not 0 < count <= 20000:
        raise ValueError('Unexpected image index size')
    table = list(TEXT.iter_unpack(read_at(main, textoff, count * TEXT.size)))
    base, size = struct.unpack_from('<2Q', symhead, 0x48)
    nlo, nlc, stro, strs, eo, ec = struct.unpack('<6I', read_at(symbols, base, 24))
    if not (0 < ec <= count and eo + ec * ENTRY.size <= size and nlo + nlc * NLIST.size <= size and stro + strs <= size):
        raise ValueError('Local symbol table out of bounds')
    entries = {va: (start, n) for va, start, n in ENTRY.iter_unpack(read_at(symbols, base + eo, ec * ENTRY.size))}

    @lru_cache(maxsize=16)
    def known_symbols(va):
        start, n = entries.get(va - region, (0, 0))
        if start + n > nlc or n > 1000000:
            raise ValueError('Image symbol table out of bounds')
        rows = NLIST.iter_unpack(read_at(symbols, base + nlo + start * NLIST.size, n * NLIST.size))
        return [(addr, name) for name, kind, section, _, addr in rows
                if not kind & 0xe0 and kind & 0xe == 0xe and section and addr >= va and name < strs]

    for pc in pcs:
        image = next(((va, length, path) for _, va, length, path in table if va <= pc < va + length), None)
        if image is None:
            yield pc, None, None, None
            continue
        va, _, path = image
        path = read_at(main, path, 512).split(b'\0', 1)[0].decode()
        match = max(((addr, name) for addr, name in known_symbols(va) if addr <= pc), default=None)
        if match is None:
            yield pc, path, None, pc - va
            continue
        addr, name = match
        name = read_at(symbols, base + stro + name, min(strs - name, 1024)).split(b'\0', 1)[0].decode(errors='replace')
        yield pc, path, name, pc - addr


def format_symbol(row):
    _, path, symbol, offset = row
    if symbol:
        return f'{path} (nearest preceding local symbol: {symbol}+{offset:#x})'
    if path:
        return f'{path} (image offset {offset:#x}; no preceding local symbol)'
    return 'outside cache image text'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('systemos', type=Path)
    parser.add_argument('address', type=lambda x: int(x, 16), nargs='*')
    parser.add_argument('--slide', type=lambda x: int(x, 16), help='Hexadecimal cache slide from the trace')
    parser.add_argument('--ui-history', type=Path, help='Text transcription of a UI history panel, including row slides')
    args = parser.parse_intermixed_args()
    if args.ui_history is not None:
        if args.address or args.slide is not None:
            parser.error('--ui-history uses its own addresses and slides')
        try:
            passes = ui_history(args.ui_history.read_text(encoding='utf-8-sig').splitlines())
        except (OSError, ValueError) as error:
            parser.error(str(error))
    elif not args.address or args.slide is None:
        parser.error('provide hexadecimal addresses and --slide, or --ui-history')
    from dissect.apfs import APFS
    from dissect.util.compression import lzbitmap

    lzbitmap.decompress = decode_zbm  # Scope: this process, no installed files modified.
    with args.systemos.open('rb') as stream:
        volume, = APFS(stream).volumes
        if '24A446' not in volume.name or not volume.name.endswith('SystemCryptex'):
            raise SystemExit('Expected a 24A446 SystemCryptex image')
        if args.ui_history is not None:
            for line in ui_history_report(volume, passes):
                print(line)
            return
        results = resolve(volume, [a - args.slide for a in args.address])
        for actual, row in zip(args.address, results):
            print(f'{actual:#x} (unslid {row[0]:#x}): {format_symbol(row)}')


if __name__ == '__main__':
    main()
