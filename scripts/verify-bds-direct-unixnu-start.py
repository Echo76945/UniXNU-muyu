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
        ("#include <Library/DevicePathLib.h>", "DevicePathLib include"),
        ("#include <Library/UefiLib.h>", "UefiLib include"),
        ("#include <Pi/PiFirmwareFile.h>", "firmware-file include"),
        ("#include <Protocol/FirmwareVolume2.h>", "firmware-volume include"),
        ("0x9B665204, 0xA133, 0x47A2", "UniXNU FILE_GUID"),
        ("DrawUniXNUDirectStartProgress (", "visual progress probe"),
        ("gBS->Stall (750000);", "visible progress settle delay"),
        ("FindUniXNUImageInFv (&Buffer, &Size, &DevicePath)", "FV image lookup"),
        ("gBS->LoadImage (", "direct image load"),
        ("gBS->StartImage (Image, NULL, NULL)", "direct image start"),
    ):
        require(fragment in source, f"boot manager is missing {description}")

    probe_start = source.find("DrawUniXNUDirectStartProgress (")
    probe_end = source.find("VOID\nEFIAPI\nPlatformBootManagerBeforeConsole", probe_start)
    require(probe_start >= 0 and probe_end > probe_start, "cannot isolate visual progress probe")
    progress = source[probe_start:probe_end]
    ordered(
        progress,
        (
            ("six-stage bounds", "(Stage > 6)"),
            ("independent GOP lookup", "if (Gop == NULL)"),
            ("console GOP lookup", "gST->ConsoleOutHandle"),
            ("GOP locate fallback", "gBS->LocateProtocol ("),
            ("reached-stage loop", "if (Index < Stage)"),
            ("first stage colour", "Colour.Red = 0xFF; Colour.Green = 0xFF; Colour.Blue = 0x00;"),
            ("second stage colour", "Colour.Red = 0xFF; Colour.Green = 0x80; Colour.Blue = 0x00;"),
            ("third stage colour", "Colour.Red = 0x00; Colour.Green = 0x40; Colour.Blue = 0xFF;"),
            ("fourth stage colour", "Colour.Red = 0x00; Colour.Green = 0xFF; Colour.Blue = 0xFF;"),
            ("fifth stage colour", "Colour.Red = 0xFF; Colour.Green = 0x00; Colour.Blue = 0xFF;"),
            ("sixth stage colour", "Colour.Red = 0xFF; Colour.Green = 0xFF; Colour.Blue = 0xFF;"),
            ("GOP fill operation", "EfiBltVideoFill"),
            ("settle delay", "gBS->Stall (750000);"),
        ),
    )

    finder_start = source.find("FindUniXNUImageInFv (")
    finder_end = source.find("// Start UniXNU directly", finder_start)
    require(
        finder_start >= 0 and finder_end > finder_start,
        "cannot isolate FV image lookup function",
    )
    finder = source[finder_start:finder_end]
    ordered(
        finder,
        (
            ("firmware-volume enumeration", "gBS->LocateHandleBuffer ("),
            ("firmware-volume protocol", "gEfiFirmwareVolume2ProtocolGuid"),
            ("PE32 section read", "Fv->ReadSection ("),
            ("PE32 section type", "EFI_SECTION_PE32"),
            ("firmware-volume device path", "DevicePathFromHandle ("),
            ("FV file path node", "EfiInitializeFwVolDevicepathNode ("),
            ("FV file path append", "AppendDevicePathNode ("),
        ),
    )

    start = source.find("StartUniXNUApplication (", finder_end)
    after_console = source.find("PlatformBootManagerAfterConsole (", start)
    require(start >= 0 and after_console > start, "cannot isolate direct-start function")
    function = source[start:after_console]
    require(
        "gImageHandle,\n                  DevicePath,\n                  Buffer," in function,
        "direct image load does not pass the located FV file path",
    )
    require(
        "gBS->LoadImage (FALSE, gImageHandle, NULL," not in function,
        "direct image load still uses an unknown source device path",
    )
    ordered(
        function,
        (
            ("application-entry marker", "DrawUniXNUDirectStartProgress (GopProtocol, 3);"),
            ("FV image lookup", "FindUniXNUImageInFv (&Buffer, &Size, &DevicePath)"),
            ("firmware-section marker", "DrawUniXNUDirectStartProgress (GopProtocol, 4);"),
            ("source-buffer load", "gBS->LoadImage ("),
            ("buffer release", "FreePool (Buffer);"),
            ("device-path release", "FreePool (DevicePath);"),
            ("image-loaded marker", "DrawUniXNUDirectStartProgress (GopProtocol, 5);"),
            ("image-start marker", "DrawUniXNUDirectStartProgress (GopProtocol, 6);"),
            ("image start", "gBS->StartImage ("),
        ),
    )
    require(
        "StartUniXNUApplication (\n  IN EFI_GRAPHICS_OUTPUT_PROTOCOL  *GopProtocol"
        in source,
        "direct-start function does not receive the BDS GOP",
    )

    platform_after = source.find("VOID\nEFIAPI\nPlatformBootManagerAfterConsole (", start)
    require(platform_after >= 0, "PlatformBootManagerAfterConsole is missing")
    console_end = source.find("\n}\n", platform_after)
    require(console_end > platform_after, "cannot isolate PlatformBootManagerAfterConsole")
    callback = source[platform_after:console_end]
    ordered(
        callback,
        (
            ("callback-entered marker", "DrawUniXNUDirectStartProgress (NULL, 1);"),
            ("GOP setup", "PostGopSetup (&GopProtocol);"),
            ("boot logo", "DisplayBootGraphic (BG_SYSTEM_LOGO);"),
            ("device-callback marker", "DrawUniXNUDirectStartProgress (GopProtocol, 2);"),
            ("direct UniXNU start", "StartUniXNUApplication (GopProtocol);"),
            ("Android fallback after UniXNU returns", "DeviceBootManagerAfterConsole ();"),
        ),
    )

    require(
        "  gEfiFirmwareVolume2ProtocolGuid\n" in inf,
        "BootManagerLib.inf does not consume FirmwareVolume2",
    )
    require(
        "  UefiLib\n" in inf,
        "BootManagerLib.inf does not link UefiLib",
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
            "Locate the FV containing UniXNU",
            "Build its full FV file device path",
            "LoadImage with the FV path and source buffer",
            "StartImage",
        ],
        "image_authorization": (
            "The full FV path lets DxeImageVerificationLib classify UniXNU "
            "as IMAGE_FROM_FV instead of disabling image verification."
        ),
        "bds_progress_blocks": [
            {
                "stage": 1,
                "colour": "yellow",
                "meaning": "PlatformBootManagerAfterConsole was entered",
            },
            {
                "stage": 2,
                "colour": "orange",
                "meaning": "platform console setup completed before the direct UniXNU start",
            },
            {
                "stage": 3,
                "colour": "blue",
                "meaning": "StartUniXNUApplication was entered",
            },
            {
                "stage": 4,
                "colour": "cyan",
                "meaning": (
                    "UniXNU PE32 section and its full firmware-volume path were found"
                ),
            },
            {
                "stage": 5,
                "colour": "magenta",
                "meaning": "LoadImage accepted the FV-path and source-buffer pair",
            },
            {
                "stage": 6,
                "colour": "white",
                "meaning": "StartImage is about to enter UniXNU",
            },
        ],
        "bds_progress_location": "six cumulative blocks along the left edge",
        "bds_progress_settle_microseconds": 750000,
        "expected_first_device_signal": "one yellow left-edge block",
        "expected_unixnu_entry_signal": "one green top-edge block held for five seconds",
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
