#!/usr/bin/env python3
"""Audit the standalone package134 battery kext before fileset insertion."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess


EXPECTED_SEGMENTS = {
    "__TEXT": 0xFFFFFFF007668000,
    "__TEXT_EXEC": 0xFFFFFFF009320000,
    "__DATA_CONST": 0xFFFFFFF008154000,
    "__DATA": 0xFFFFFFF00BACC000,
}
CPU_TYPE_ARM64 = 0x0100000C
CPU_SUBTYPE_ARM64E = 2
MH_KEXT_BUNDLE = 11
LC_SEGMENT_64 = 0x19
LC_DYLD_CHAINED_FIXUPS = 0x80000034
DYLIB_COMMANDS = {
    0xC,
    0x80000018,
    0x8000001F,
    0x20,
    0x80000023,
}


def command_lines(tool: list[str]) -> list[str]:
    result = subprocess.run(
        tool,
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    return result.stdout.splitlines()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--imports", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()

    data = args.bundle.read_bytes()
    if len(data) < 32:
        raise SystemExit("linked bundle is shorter than a Mach-O header")
    magic, cpu_type, cpu_subtype, file_type, command_count, command_size = (
        struct.unpack_from("<6I", data)
    )
    if magic != 0xFEEDFACF:
        raise SystemExit("linked bundle is not a thin 64-bit Mach-O")
    if cpu_type != CPU_TYPE_ARM64:
        raise SystemExit(f"linked bundle CPU type is {cpu_type:#x}, expected ARM64")
    if cpu_subtype & 0xFFFFFF != CPU_SUBTYPE_ARM64E:
        raise SystemExit("linked bundle is not arm64e")
    if file_type != MH_KEXT_BUNDLE:
        raise SystemExit(
            f"linked bundle file type is {file_type}, expected MH_KEXT_BUNDLE"
        )

    segments: dict[str, tuple[int, int, int]] = {}
    chained_fixups = False
    dylib_commands = 0
    cursor = 32
    for _ in range(command_count):
        command, size = struct.unpack_from("<II", data, cursor)
        if size < 8 or cursor + size > 32 + command_size:
            raise SystemExit("invalid Mach-O load-command extent")
        if command == LC_SEGMENT_64:
            name = data[cursor + 8:cursor + 24].rstrip(b"\0").decode("ascii")
            address, memory_size, file_offset, file_size = struct.unpack_from(
                "<QQQQ", data, cursor + 24
            )
            segments[name] = (address, memory_size, file_size)
            if not file_offset <= len(data):
                raise SystemExit(f"{name} file offset is outside the bundle")
        elif command == LC_DYLD_CHAINED_FIXUPS:
            chained_fixups = True
        elif command in DYLIB_COMMANDS:
            dylib_commands += 1
        cursor += size

    for name, expected_address in EXPECTED_SEGMENTS.items():
        actual = segments.get(name)
        if actual is None:
            raise SystemExit(f"bundle is missing required segment {name}")
        if actual[0] != expected_address:
            raise SystemExit(
                f"{name} is at {actual[0]:#x}, expected {expected_address:#x}"
            )
    if not chained_fixups:
        raise SystemExit("bundle has no chained-fixup load command")
    if dylib_commands:
        raise SystemExit(f"bundle retains {dylib_commands} dylib load commands")

    symbols = command_lines(["xcrun", "nm", "-m", str(args.bundle)])
    defined_global = set()
    for line in symbols:
        match = re.search(r"\bexternal\s+(\S+)$", line)
        if match and "(undefined)" not in line:
            defined_global.add(match.group(1))
    kmod_symbols = {name for name in defined_global if name in ("_kmod_info", "kmod_info")}
    if len(kmod_symbols) != 1:
        raise SystemExit(f"expected one defined kmod_info symbol, found {sorted(kmod_symbols)}")

    imports = {
        line.strip()
        for line in command_lines(["xcrun", "nm", "-u", str(args.bundle)])
        if line.strip()
    }
    expected_imports = {
        line.strip()
        for line in args.imports.read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    if imports != expected_imports:
        missing = sorted(expected_imports - imports)
        extra = sorted(imports - expected_imports)
        raise SystemExit(f"bundle import mismatch: missing={missing} extra={extra}")

    required_calls = {
        "__ZN15IOPMPowerSource18setCurrentCapacityEj",
        "__ZN15IOPMPowerSource14setMaxCapacityEj",
        "__ZN15IOPMPowerSource10setVoltageEj",
        "__ZN15IOPMPowerSource11setAmperageEi",
        "__ZN15IOPMPowerSource20setExternalConnectedEb",
        "__ZN15IOPMPowerSource13setIsChargingEb",
        "__ZN15IOPMPowerSource12updateStatusEv",
    }
    absent_calls = sorted(required_calls - imports)
    if absent_calls:
        raise SystemExit(f"bundle lacks battery publication calls: {absent_calls}")

    report = {
        "passed": True,
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
        "architecture": "arm64e",
        "filetype": "MH_KEXT_BUNDLE",
        "segments": {
            name: {
                "va": hex(address),
                "vmsize": memory_size,
                "filesize": file_size,
            }
            for name, (address, memory_size, file_size) in segments.items()
        },
        "chained_fixups": chained_fixups,
        "kmod_symbols": sorted(kmod_symbols),
        "import_count": len(imports),
        "required_battery_calls": sorted(required_calls),
        "narrow_read_only_scope": True,
    }
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
