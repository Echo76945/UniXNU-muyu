#!/usr/bin/env python3
"""Verify the Mu-Silicium SEC to DXE device-tree handoff patch."""

import argparse
import hashlib
import json
from pathlib import Path


ENTRY_ARG_GUID = "DAEE82E6-8090-4E72-BFB9-78C13CD4E359"
ENTRY_ARG_MARKER = "UNIXNUSEC: entry argument"


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def ordered(source, anchors):
    cursor = 0
    for name, anchor in anchors:
        position = source.find(anchor, cursor)
        require(position >= 0, f"missing or out-of-order anchor: {name}")
        cursor = position + len(anchor)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mu_silicium", type=Path, help="patched Mu-Silicium checkout")
    parser.add_argument("--json", type=Path, help="write a machine-readable report")
    args = parser.parse_args()

    checkout = args.mu_silicium.resolve()
    entry = checkout / "Silicon/Silicium/SiliciumPkg/Sec/AArch64/ModuleEntryPoint.S"
    sec = checkout / "Silicon/Silicium/SiliciumPkg/Sec/Sec.c"
    for path in (entry, sec):
        require(path.is_file(), f"missing patched source: {path}")

    entry_source = entry.read_text(encoding="utf-8")
    sec_source = sec.read_text(encoding="utf-8")

    ordered(
        entry_source,
        (
            ("save incoming x0", "mov   x19, x0"),
            ("platform assembly initialization", "bl    ASM_PFX (PlatformAssemblyInitialize)"),
            ("restore incoming x0", "mov   x0, x19"),
            ("SecEntry address", "ldr   x16, =ASM_PFX (SecEntry)"),
            ("SecEntry call", "blr   x16"),
        ),
    )

    for fragment, description in (
        (ENTRY_ARG_MARKER, "entry-argument diagnostic marker"),
        ("0xDAEE82E6, 0x8090, 0x4E72", "entry-argument HOB GUID"),
        ("STATIC UINT64  mEntryArg", "saved entry argument"),
        ("SecEntry (\n  IN UINT64  Dtb\n  )", "SecEntry DTB parameter"),
        ("mEntryArg = Dtb;", "DTB capture"),
        ("BuildGuidHob (&mEntryArgHobGuid, sizeof (UINT64))", "entry-argument HOB"),
        ("*EntryArg = mEntryArg;", "HOB data write"),
    ):
        require(fragment in sec_source, f"SEC source is missing {description}")

    initialize = sec_source.find("Status = InitializeMemory ();")
    build_hob = sec_source.find("BuildGuidHob (&mEntryArgHobGuid", initialize)
    cpu_hob = sec_source.find("BuildCpuHob (", initialize)
    decompress = sec_source.find("Status = DecompressFirstFv ();", initialize)
    require(initialize >= 0, "InitializeMemory call is missing")
    require(build_hob > initialize, "entry-argument HOB precedes memory initialization")
    require(0 < build_hob < cpu_hob < decompress, "entry-argument HOB is out of order")

    files = {
        "module_entry": {
            "path": str(entry),
            "sha256": sha256(entry),
        },
        "sec": {
            "path": str(sec),
            "sha256": sha256(sec),
        },
    }
    report = {
        "schema": 1,
        "status": "pass",
        "source_root": str(checkout),
        "entry_argument_guid": ENTRY_ARG_GUID,
        "entry_argument_marker": ENTRY_ARG_MARKER,
        "handoff": "BootShim x0 -> SEC x19 -> DTB GUID HOB -> DXE",
        "files": files,
    }
    text = json.dumps(report, indent=2) + "\n"
    if args.json is not None:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(text, encoding="utf-8")
    print(text, end="")


if __name__ == "__main__":
    main()
