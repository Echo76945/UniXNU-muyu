#!/usr/bin/env python3
"""Set MH_KEXT_BUNDLE after linking with standalone arm64e fixup encoding."""

from __future__ import annotations

import argparse
from pathlib import Path
import struct


MH_BUNDLE = 8
MH_KEXT_BUNDLE = 11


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
    file_type, = struct.unpack_from("<I", data, 12)
    if file_type != MH_BUNDLE:
        raise SystemExit(f"expected MH_BUNDLE before finalization, got {file_type}")
    struct.pack_into("<I", data, 12, MH_KEXT_BUNDLE)
    args.bundle.write_bytes(data)
    print("filetype=MH_KEXT_BUNDLE chained_fixups=standalone-arm64e")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
