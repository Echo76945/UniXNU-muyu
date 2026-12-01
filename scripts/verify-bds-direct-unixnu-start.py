#!/usr/bin/env python3
"""Verify the Mu-Silicium BDS direct-start patch for UniXNU.efi."""

import argparse
import hashlib
import json
from pathlib import Path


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
    boot_manager = (
        checkout
        / "Silicon/Silicium/SiliciumPkg/Library/BootManagerLib/BootManager.c"
    )
    library = (
        checkout
        / "Silicon/Silicium/SiliciumPkg/Library/BootManagerLib/BootManagerLib.inf"
    )
    for path in (boot_manager, library):
        require(path.is_file(), f"missing patched source: {path}")

    source = boot_manager.read_text(encoding="utf-8")
    inf = library.read_text(encoding="utf-8")

    for fragment, description in (
        ("#include <Library/DxeServicesLib.h>", "DxeServicesLib include"),
        ("#include <Pi/PiFirmwareFile.h>", "firmware-file include"),
        ("0x9B665204, 0xA133, 0x47A2", "UniXNU FILE_GUID"),
        ("gBS->LoadImage (FALSE, gImageHandle, NULL, Buffer, Size, &Image)", "direct image load"),
        ("gBS->StartImage (Image, NULL, NULL)", "direct image start"),
    ):
        require(fragment in source, f"boot manager is missing {description}")

    start = source.find("StartUniXNUApplication (")
    after_console = source.find("PlatformBootManagerAfterConsole (", start)
    require(start >= 0 and after_console > start, "cannot isolate direct-start function")
    function = source[start:after_console]
    require(
        "DevicePathFromHandle" not in function,
        "direct-start function must not rebuild a device path from BDS",
    )
    ordered(
        function,
        (
            ("PE32 section lookup", "GetSectionFromAnyFv ("),
            ("source-buffer load", "gBS->LoadImage ("),
            ("buffer release", "FreePool (Buffer);"),
            ("image start", "gBS->StartImage ("),
        ),
    )

    platform_after = source.find("VOID\nEFIAPI\nPlatformBootManagerAfterConsole (", start)
    require(platform_after >= 0, "PlatformBootManagerAfterConsole is missing")
    console_end = source.find("\n}\n", platform_after)
    require(console_end > platform_after, "cannot isolate PlatformBootManagerAfterConsole")
    callback = source[platform_after:console_end]
    ordered(
        callback,
        (
            ("secondary after-console callback", "DeviceBootManagerAfterConsole ();"),
            ("direct UniXNU start", "StartUniXNUApplication ();"),
        ),
    )

    require(
        "  DxeServicesLib\n" in inf,
        "BootManagerLib.inf does not link DxeServicesLib",
    )

    files = {
        "boot_manager": boot_manager,
        "library": library,
    }
    report = {
        "schema": 1,
        "status": "pass",
        "source_root": str(checkout),
        "mechanism": "BDS PlatformBootManagerAfterConsole direct FV application start",
        "application_guid": "9B665204-A133-47A2-9396-9E2B370A4E25",
        "start_sequence": [
            "GetSectionFromAnyFv",
            "LoadImage with a source buffer",
            "StartImage",
        ],
        "expected_first_device_signal": "one green top-edge handoff block",
        "files": {
            name: {
                "path": str(path),
                "sha256": sha256(path),
            }
            for name, path in files.items()
        },
    }
    text = json.dumps(report, indent=2) + "\n"
    if args.json is not None:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(text, encoding="utf-8")
    print(text, end="")


if __name__ == "__main__":
    main()
