#!/usr/bin/env python3
"""Remove the link-only libSystem load command and mark the image as a kext."""

from __future__ import annotations

import argparse
from pathlib import Path
import struct


MH_BUNDLE = 8
MH_KEXT_BUNDLE = 11
LC_LOAD_DYLIB = 0xC
LC_LOAD_WEAK_DYLIB = 0x80000018
LC_REEXPORT_DYLIB = 0x8000001F
LC_LAZY_LOAD_DYLIB = 0x20
LC_LOAD_UPWARD_DYLIB = 0x80000023
DYLIB_COMMANDS = {
    LC_LOAD_DYLIB,
    LC_LOAD_WEAK_DYLIB,
    LC_REEXPORT_DYLIB,
    LC_LAZY_LOAD_DYLIB,
    LC_LOAD_UPWARD_DYLIB,
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()

    data = bytearray(args.bundle.read_bytes())
    if len(data) < 32:
        raise SystemExit("linked bundle is shorter than a Mach-O header")
    magic, = struct.unpack_from("<I", data)
    if magic != 0xFEEDFACF:
        raise SystemExit("linked output is not a thin 64-bit Mach-O")
    file_type, command_count, command_size = struct.unpack_from("<III", data, 12)
    # Current Apple ld can emit a real MH_KEXT_BUNDLE directly. Keep this
    # finalizer compatible with the older bundle-then-retype path so the
    # workflow remains reproducible across Xcode toolchains.
    if file_type == MH_KEXT_BUNDLE:
        print("filetype=MH_KEXT_BUNDLE already-finalized=1")
        return 0
    if file_type != MH_BUNDLE:
        raise SystemExit(f"expected MH_BUNDLE or MH_KEXT_BUNDLE, got {file_type}")

    cursor = 32
    commands = []
    removed = []
    for _ in range(command_count):
        command, size = struct.unpack_from("<II", data, cursor)
        if size < 8 or cursor + size > 32 + command_size:
            raise SystemExit("invalid Mach-O load-command extent")
        if command in DYLIB_COMMANDS:
            name_offset, = struct.unpack_from("<I", data, cursor + 8)
            if name_offset >= size:
                raise SystemExit("invalid dylib name offset")
            end = data.find(b"\0", cursor + name_offset, cursor + size)
            if end < 0:
                raise SystemExit("unterminated dylib load-command name")
            name = data[cursor + name_offset:end].decode("utf-8")
            if name not in ("/usr/lib/libSystem.B.dylib", "/usr/lib/libSystem.dylib"):
                raise SystemExit(f"unexpected linked dylib dependency: {name}")
            removed.append(name)
        else:
            commands.append(bytes(data[cursor:cursor + size]))
        cursor += size

    if not removed:
        raise SystemExit("expected one link-only libSystem dependency")
    if len(removed) != 1:
        raise SystemExit(f"expected one libSystem dependency, found {len(removed)}")

    packed = b"".join(commands)
    if len(packed) > command_size:
        raise SystemExit("compacted load commands exceed their original space")
    data[32:32 + command_size] = packed + bytes(command_size - len(packed))
    struct.pack_into("<III", data, 12, MH_KEXT_BUNDLE, len(commands), len(packed))
    args.bundle.write_bytes(data)
    print("filetype=MH_KEXT_BUNDLE removed_link_only_dependency=libSystem")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
