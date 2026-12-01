#!/usr/bin/env python3
"""Verify the pinned UniXNU-to-DarwinBoot handoff-probe patch."""

import argparse
import hashlib
import json
from pathlib import Path


STAGES = (
    "UniXNU application entry",
    "UniXNUBootEntry called",
    "loader protocol located",
    "immediately before Loader->Boot",
)
ENTRY_SETTLE_US = 5_000_000
STAGE_SETTLE_US = 250_000
PAYLOAD_STAGES = (
    "SEC entry-argument HOB",
    "readable firmware FDT",
    "non-empty /chosen initrd range",
    "ramdisk BlockIo device path",
    "ramdisk SimpleFileSystem child",
)
PAYLOAD_SETTLE_US = 8_000_000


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
    parser.add_argument("checkout", type=Path, help="patched UniXNU checkout")
    parser.add_argument("--json", type=Path, help="write a machine-readable report")
    args = parser.parse_args()

    checkout = args.checkout.resolve()
    application = (
        checkout / "package/UniXNUPkg/Application/UniXNU/UniXNU.c"
    )
    boot = checkout / "package/UniXNUPkg/Library/UniXNULib/Boot.c"
    main = checkout / "package/UniXNUPkg/Library/UniXNULib/Main.c"
    header = checkout / "package/UniXNUPkg/Include/Library/UniXNULib.h"
    library = checkout / "package/UniXNUPkg/Library/UniXNULib/UniXNULib.inf"
    probe = checkout / "package/UniXNUPkg/Library/UniXNULib/HandoffProbe.c"
    for path in (application, boot, main, header, library, probe):
        require(path.is_file(), f"missing patched source: {path}")

    application_source = application.read_text(encoding="utf-8")
    boot_source = boot.read_text(encoding="utf-8")
    main_source = main.read_text(encoding="utf-8")
    header_source = header.read_text(encoding="utf-8")
    library_source = library.read_text(encoding="utf-8")
    probe_source = probe.read_text(encoding="utf-8")

    require(
        application_source.count("UniXNUHandoffProbe (1);") == 1,
        "application entry must mark stage 1 exactly once",
    )
    ordered(
        application_source,
        (
            ("application entry", "UniXNUApplicationEntry ("),
            ("stage 1", "UniXNUHandoffProbe (1);"),
            ("host classification", "Host = UniXNUHostApplication;"),
            ("run", "Status = UniXNURun (ImageHandle, Host);"),
        ),
    )

    require(
        boot_source.count("UniXNUHandoffProbe (2);") == 1,
        "BootEntry must mark stage 2 exactly once",
    )
    require(
        "UniXNULog (\"boot: entry '%a' (%s)\", (Entry->Id != NULL) ? Entry->Id : \"?\", Entry->Title);\n"
        "  UniXNUHandoffProbe (2);\n"
        "\n"
        "  if (Entry->KextConfigError) {"
        in boot_source,
        "stage 2 must immediately follow BootEntry logging",
    )

    xnu_start = boot_source.find("RunXnu (")
    boot_entry = boot_source.find("UniXNUBootEntry (", xnu_start)
    require(xnu_start >= 0 and boot_entry > xnu_start, "cannot isolate RunXnu")
    run_xnu = boot_source[xnu_start:boot_entry]
    ordered(
        run_xnu,
        (
            ("loader locate", "gBS->LocateProtocol (&gUniXNULoaderProtocolGuid"),
            ("stage 3", "UniXNUHandoffProbe (3);"),
            ("loader validation", "Loader->Revision != UNIXNU_LOADER_REVISION_1"),
            ("kext staging", "Status = UniXNUStageKexts ("),
            ("stage 4", "UniXNUHandoffProbe (4);"),
            ("loader boot", "Status = Loader->Boot (Loader, &Request);"),
        ),
    )
    require(
        "  UniXNUHandoffProbe (4);\n"
        "  Status = Loader->Boot (Loader, &Request);"
        in run_xnu,
        "stage 4 must be immediately before Loader->Boot",
    )

    require(
        "HANDOFF_PROBE_COUNT            4" in probe_source,
        "probe must define exactly four stages",
    )
    require(
        f"HANDOFF_PROBE_ENTRY_SETTLE_US  {ENTRY_SETTLE_US}" in probe_source,
        "entry-stage settle interval is missing",
    )
    require(
        f"HANDOFF_PROBE_SETTLE_US        {STAGE_SETTLE_US}" in probe_source,
        "probe settle interval is missing",
    )
    for fragment, description in (
        ("gST->ConsoleOutHandle", "console GOP lookup"),
        ("gBS->LocateProtocol (", "GOP locate fallback"),
        ("Height / 16", "top bar height"),
        ("Width / HANDOFF_PROBE_COUNT", "block width"),
        ("EfiBltVideoFill", "video fill"),
        ("if (Index < Stage)", "cumulative stage colouring"),
        ("if (Stage == 1) {", "entry-stage-specific settle branch"),
        ("gBS->Stall (HANDOFF_PROBE_ENTRY_SETTLE_US);", "entry settle delay"),
        ("gBS->Stall (HANDOFF_PROBE_SETTLE_US);", "later-stage settle delay"),
    ):
        require(fragment in probe_source, f"probe is missing {description}")

    require(
        "UniXNUHandoffProbe (" in header_source,
        "public handoff-probe declaration is missing",
    )
    require(
        "  HandoffProbe.c" in library_source,
        "UniXNULib.inf does not build HandoffProbe.c",
    )

    require(
        main_source.count("UniXNUPayloadProbe ();") == 1,
        "Main.c must call the payload probe exactly once",
    )
    ordered(
        main_source,
        (
            ("connect all", "UniXNUConnectAll ();"),
            ("payload probe", "UniXNUPayloadProbe ();"),
            ("configuration load", "UniXNUConfigLoad (ImageHandle, &Config);"),
        ),
    )
    require(
        "UniXNUPayloadProbe (" in header_source,
        "public payload-probe declaration is missing",
    )
    require(
        "  HobLib" in library_source,
        "UniXNULib.inf does not consume HobLib",
    )

    for fragment, description in (
        ("PAYLOAD_PROBE_COUNT            5", "five payload stages"),
        (
            f"PAYLOAD_PROBE_SETTLE_US        {PAYLOAD_SETTLE_US}",
            "payload-stage settle interval",
        ),
        ("0xDAEE82E6, 0x8090, 0x4E72", "entry-argument HOB GUID"),
        ("0xA9C6827C, 0x1BD8, 0x410C", "ramdisk vendor GUID"),
        ("#include <Pi/PiBootMode.h>", "PI boot-mode definition"),
        ("#include <Pi/PiHob.h>", "HOB structure definitions"),
        ("GetFirstGuidHob (&mEntryArgHobGuid)", "SEC HOB lookup"),
        ("FdtCheckHeader", "FDT header validation"),
        ('FdtPathOffset (Fdt, "/chosen")', "/chosen lookup"),
        ('"linux,initrd-start"', "initrd start property"),
        ('"linux,initrd-end"', "initrd end property"),
        ("LocateHandleBuffer (ByProtocol, ProtocolGuid", "protocol enumeration"),
        ("&gEfiBlockIoProtocolGuid", "BlockIo lookup"),
        ("&gEfiSimpleFileSystemProtocolGuid", "SimpleFileSystem lookup"),
        ("Y          = Height - BarHeight", "bottom-edge placement"),
        ("UniXNUPayloadProbe (", "payload-probe implementation"),
    ):
        require(fragment in probe_source, f"payload probe is missing {description}")
    ordered(
        probe_source,
        (
            ("entry HOB", "GetFirstGuidHob (&mEntryArgHobGuid)"),
            ("FDT header", "FdtCheckHeader"),
            ("initrd range", "PayloadProbeInitrdRange"),
            ("BlockIo", "PayloadProbeHasRamDiskProtocol (&gEfiBlockIoProtocolGuid)"),
            (
                "SimpleFileSystem",
                "PayloadProbeHasRamDiskProtocol (&gEfiSimpleFileSystemProtocolGuid)",
            ),
        ),
    )

    files = {
        "application": application,
        "boot": boot,
        "main": main,
        "header": header,
        "library": library,
        "probe": probe,
    }
    report = {
        "schema": 1,
        "status": "pass",
        "source_root": str(checkout),
        "stage_count": len(STAGES),
        "stage_order": list(STAGES),
        "entry_settle_microseconds": ENTRY_SETTLE_US,
        "later_stage_settle_microseconds": STAGE_SETTLE_US,
        "panel": "four cumulative blocks along the top edge",
        "payload_probe": {
            "stage_count": len(PAYLOAD_STAGES),
            "stage_order": list(PAYLOAD_STAGES),
            "settle_microseconds": PAYLOAD_SETTLE_US,
            "panel": "five cumulative blocks along the bottom edge",
        },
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
