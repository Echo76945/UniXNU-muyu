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
    "ramdisk BlockIo handle matched by vendor device path",
    "SimpleFileSystem protocol found on a connected ramdisk or partition-child handle",
)
PAYLOAD_SETTLE_US = 250_000
PAYLOAD_CONNECT_PASSES = 3
CONFIG_STAGES = (
    "configuration load started",
    "payload SimpleFileSystem handle received",
    "payload ramdisk volume identified",
    "SimpleFileSystem protocol opened",
    "volume root opened",
    "unixnu.toml opened",
    "unixnu.toml metadata read",
    "unixnu.toml contents read",
    "TOML parsed",
    "boot entries discovered",
)
CONFIG_SETTLE_US = 250_000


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
    config = checkout / "package/UniXNUPkg/Library/UniXNULib/Config.c"
    header = checkout / "package/UniXNUPkg/Include/Library/UniXNULib.h"
    library = checkout / "package/UniXNUPkg/Library/UniXNULib/UniXNULib.inf"
    probe = checkout / "package/UniXNUPkg/Library/UniXNULib/HandoffProbe.c"
    internal = checkout / "package/UniXNUPkg/Library/UniXNULib/Internal.h"
    volume = checkout / "package/UniXNUPkg/Library/UniXNULib/Volume.c"
    for path in (
        application,
        boot,
        main,
        config,
        header,
        library,
        probe,
        internal,
        volume,
    ):
        require(path.is_file(), f"missing patched source: {path}")

    application_source = application.read_text(encoding="utf-8")
    boot_source = boot.read_text(encoding="utf-8")
    main_source = main.read_text(encoding="utf-8")
    config_source = config.read_text(encoding="utf-8")
    header_source = header.read_text(encoding="utf-8")
    library_source = library.read_text(encoding="utf-8")
    probe_source = probe.read_text(encoding="utf-8")
    internal_source = internal.read_text(encoding="utf-8")
    volume_source = volume.read_text(encoding="utf-8")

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
        main_source.count("PayloadVolume = UniXNUPayloadProbe ();") == 1,
        "Main.c must capture the payload-probe handle exactly once",
    )
    ordered(
        main_source,
        (
            ("connect all", "UniXNUConnectAll ();"),
            ("payload probe", "PayloadVolume = UniXNUPayloadProbe ();"),
            ("configuration load", "UniXNUConfigLoad (ImageHandle, PayloadVolume, &Config);"),
        ),
    )
    require(
        "UniXNUPayloadProbe (" in header_source,
        "public payload-probe declaration is missing",
    )
    require(
        "UniXNUPayloadProbeNotice (" in header_source
        and "UniXNUPayloadProbeNotice (Config->Notice, sizeof (Config->Notice));" in config_source,
        "SFS failure notice must expose the probe's connection and protocol statuses",
    )
    require(
        "} else if (!RamDiskSeen && (Config->Error[0] == '\\0')) {" in config_source
        and config_source.index("UniXNUPayloadProbeNotice (Config->Notice, sizeof (Config->Notice));", config_source.index("} else if (!RamDiskSeen"))
        < config_source.index("payload SFS handle missing", config_source.index("} else if (!RamDiskSeen")),
        "missing-SFS fallback must show probe diagnostics before its generic fallback text",
    )
    require(
        "  HobLib" in library_source,
        "UniXNULib.inf does not consume HobLib",
    )
    require(
        "gEfiDiskIoProtocolGuid" in library_source,
        "UniXNULib.inf does not declare the DiskIo protocol dependency",
    )

    for fragment, description in (
        ("PAYLOAD_PROBE_COUNT            5", "five payload stages"),
        ("PAYLOAD_PROBE_BOOT_SECTOR_BYTES 512", "512-byte diagnostic read size"),
        ("PAYLOAD_PROBE_MAX_IO_ALIGN     4096", "bounded power-of-two I/O alignment"),
        (
            f"PAYLOAD_PROBE_SETTLE_US        {PAYLOAD_SETTLE_US}",
            "payload-stage settle interval",
        ),
        (
            f"PAYLOAD_PROBE_CONNECT_PASSES   {PAYLOAD_CONNECT_PASSES}",
            "bounded payload-controller connection passes",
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
        ("gBS->LocateHandleBuffer (", "BlockIo protocol enumeration"),
        ("PayloadProbeFindRamDiskFileSystem (", "ramdisk and partition-child lookup"),
        ("PayloadProbeDevicePath (Path)", "inherited ramdisk device-path match"),
        ("(*RamDiskHandleCount)++", "enumerating all matching parent and child handles"),
        ("BlockIo->Media->LogicalPartition", "identifying logical-partition children"),
        ("&gEfiDiskIoProtocolGuid", "DiskIo presence on the ramdisk handle"),
        ("DiskIo->ReadDisk (", "reading the payload boot sector as a byte-addressed FAT probe"),
        ("BootSectorAllocation = AllocatePool (", "read buffer backing allocation"),
        ("Alignment = MAX (BlockIo->Media->IoAlign, 1U)", "zero-safe I/O alignment normalization"),
        ("~((UINTN)Alignment - 1)", "manual IoAlign pointer adjustment"),
        ("FreePool (BootSectorAllocation)", "matching release for the read buffer allocation"),
        ("PAYLOAD_PROBE_BOOT_SECTOR_BYTES,", "full 512-byte boot-sector probe"),
        ("BlockIo->Media->BlockSize", "ramdisk BlockIo geometry"),
        ("BlockIo->Media->LastBlock", "ramdisk BlockIo capacity"),
        ("gBS->ConnectController (Handles[Index], NULL, NULL, TRUE)", "connecting matching ramdisk controllers"),
        ("for (Pass = 0; Pass < PAYLOAD_PROBE_CONNECT_PASSES; Pass++)", "re-enumerating after each bounded connection pass"),
        ("if (!EFI_ERROR (*FileSystemStatus))", "selecting the matching handle with SFS"),
        ("return FileSystemHandle;", "returned ramdisk SFS handle"),
        ("&gEfiBlockIoProtocolGuid", "BlockIo lookup"),
        ("&gEfiSimpleFileSystemProtocolGuid", "SimpleFileSystem lookup"),
        ("BlockIoStatus", "BlockIo enumeration status"),
        ("FileSystemStatus", "same-handle SFS query status"),
        ("HandleProtocol (", "same-handle SFS protocol query"),
        ("blockio=%r handles=%u ramdisks=%u logical=%u ramdisk=%p bs=%u align=%u last=%lu diskio=%r read=%r connect_passes=%u connect=%r sfs_handle=%p sfs=%r", "parent/child handle, geometry, disk read, connection and SFS diagnostics"),
        ("BPB bps=%u spc=%u total=%u fat=%u sig=%x", "runtime FAT boot-sector fields"),
        ("BootSector + 510", "boot signature in bytes 510 and 511"),
        ("InitrdStart,", "runtime FDT initrd start in menu status"),
        ("InitrdBytes,", "runtime FDT initrd length in menu status"),
        ("h%up%un%u c%x d%xr%x s%x L=%lx i%lx+%lx f%u/%x/%x", "compact menu-visible runtime range, BPB and SFS status"),
        ("UniXNUPayloadProbeNotice (", "menu notice accessor"),
        ("Y          = Height - BarHeight", "bottom-edge placement"),
        ("UniXNUPayloadProbe (", "payload-probe implementation"),
    ):
        require(fragment in probe_source, f"payload probe is missing {description}")
    for fragment, description in (
        ('"muyu,kernel-tail-probe"', "candidate-specific FDT property"),
        ("M5TAIL-PROBE-20261204", "candidate-specific probe identity"),
        ("KERNEL_TAIL_PROBE_MAX_FDT     (2U * 1024U * 1024U)", "bounded FDT size"),
        ("Offset = FdtBytes;", "tail immediately follows exact FDT"),
        ("KernelTailProbeRangeMapped (", "memory-map validation before tail read"),
        ("Descriptor->Type != EfiConventionalMemory", "conventional-memory whitelist"),
        ("Descriptor->Type != EfiLoaderData", "loader-data whitelist"),
        ("Descriptor->Type != EfiBootServicesData", "boot-services-data whitelist"),
        ("Descriptor->Type != EfiRuntimeServicesData", "runtime-services-data whitelist"),
        ("mKernelTailProbeRecord[]", "fixed-size probe record"),
        ("'M', '5', 'H', 'E', 'A', 'D', '0', '1'", "leading sentinel"),
        ("'M', '5', 'E', 'N', 'D', '0', '0', '1'", "trailing sentinel"),
        ('mKernelTailProbeStatus = "FDT-UNSAFE"', "unmapped FDT refusal"),
        ('mKernelTailProbeStatus = "TAIL-UNSAFE"', "unmapped full-tail refusal"),
        ('mKernelTailProbeStatus = "BAD-TAIL"', "tail mismatch status"),
        ("UniXNUKernelTailProbeNotice", "menu-visible tail result"),
        ('"tail %a; FV config read"', "compact tail result text"),
    ):
        require(fragment in probe_source, f"kernel-tail probe is missing {description}")
    tail_check_start = probe_source.find("CheckKernelTailProbe (")
    payload_probe_start = probe_source.find("UniXNUPayloadProbe (")
    tail_check_source = probe_source[tail_check_start:payload_probe_start]
    ordered(
        tail_check_source,
        (
            ("mapped FDT header", "KernelTailProbeRangeMapped (Address, 40)"),
            ("bounded FDT length", "KERNEL_TAIL_PROBE_MAX_FDT"),
            ("checked range arithmetic", "Address > MAX_UINT64 - Offset"),
            ("memory descriptor check", "KernelTailProbeRangeMapped (Address, (UINTN)Offset + sizeof"),
            ("FDT identity property", 'FdtGetProp (Fdt, Chosen, "muyu,kernel-tail-probe"'),
            ("only then read fixed sentinel", "CompareMem (Record, mKernelTailProbeRecord"),
        ),
    )
    payload_probe_start = probe_source.find("UniXNUPayloadProbe (")
    require(payload_probe_start >= 0, "cannot isolate the payload probe")
    payload_probe_source = probe_source[payload_probe_start:]
    payload_handle_lookup_start = probe_source.find(
        "PayloadProbeFindRamDiskFileSystem ("
    )
    require(
        payload_handle_lookup_start >= 0,
        "cannot isolate the ramdisk parent/child handle lookup",
    )
    payload_handle_lookup_source = probe_source[payload_handle_lookup_start:]
    ordered(
        payload_handle_lookup_source,
        (
            ("non-partition media", "!BlockIo->Media->LogicalPartition"),
            ("read sector zero", "*ReadStatus = DiskIo->ReadDisk ("),
            ("successful read", "if (!EFI_ERROR (*ReadStatus))"),
            ("sector size", "BootSector + 11"),
            ("16-bit total sectors", "BootSector + 19"),
            ("32-bit fallback", "if (*BpbTotalSectors == 0)"),
            ("32-bit total sectors", "BootSector + 32"),
            ("signature", "BootSector + 510"),
        ),
    )
    require(
        "*FileSystemStatus = gBS->HandleProtocol (" in payload_handle_lookup_source
        and "Handles[Index]," in payload_handle_lookup_source
        and "&gEfiSimpleFileSystemProtocolGuid," in payload_handle_lookup_source
        and "*FileSystemHandle = Handles[Index];" in payload_handle_lookup_source
        and "(*RamDiskHandleCount)++" in payload_handle_lookup_source
        and "gBS->ConnectController (Handles[Index], NULL, NULL, TRUE)" in payload_handle_lookup_source
        and "for (Pass = 0; Pass < PAYLOAD_PROBE_CONNECT_PASSES; Pass++)" in payload_handle_lookup_source
        and "BlockIo->Media->LogicalPartition" in payload_handle_lookup_source
        and "&gEfiDiskIoProtocolGuid" in payload_handle_lookup_source
        and "DiskIo->ReadDisk (" in payload_handle_lookup_source
        and "PAYLOAD_PROBE_BOOT_SECTOR_BYTES," in payload_handle_lookup_source
        and "BlockIo->Media->BlockSize" in payload_handle_lookup_source
        and "BlockIo->Media->LastBlock" in payload_handle_lookup_source
        and "if (!EFI_ERROR (*FileSystemStatus))" in payload_handle_lookup_source
        and "return FileSystemHandle;" in payload_probe_source,
        "payload probe must connect and re-enumerate ramdisk parent/child handles, then return one carrying SFS",
    )
    require(
        "EFI_HANDLE            PayloadVolume;" in main_source
        and "PayloadVolume = UniXNUPayloadProbe ();" in main_source,
        "Main.c must keep the returned payload handle in function scope",
    )
    ordered(
        probe_source,
        (
            ("entry HOB", "GetFirstGuidHob (&mEntryArgHobGuid)"),
            ("mapped FDT header before parsing", "KernelTailProbeRangeMapped (Dtb, 40)"),
            ("FDT header", "FdtCheckHeader"),
            ("initrd range", "PayloadProbeInitrdRange"),
            ("BlockIo", "BlockIoStatus = PayloadProbeFindRamDiskFileSystem ("),
            ("SimpleFileSystem", "if (FileSystemHandle != NULL)"),
        ),
    )
    require(
        "PaintPayloadProbe (Stage, (Stage < PAYLOAD_PROBE_COUNT));" in payload_probe_source
        and "else if ((Index == Stage) && Failed)" in probe_source,
        "payload probe must mark the first failed, unvisited stage red",
    )

    require(
        f"CONFIG_PROBE_COUNT             {len(CONFIG_STAGES)}" in probe_source,
        "configuration probe must define exactly ten stages",
    )
    require(
        f"CONFIG_PROBE_SETTLE_US         {CONFIG_SETTLE_US}" in probe_source,
        "configuration-stage settle interval is missing",
    )
    require(
        "UniXNUConfigProbe (" in internal_source,
        "internal configuration-probe declaration is missing",
    )
    if "TryFirmwareVolumeConfig (" in config_source:
        require(
            "Status != EFI_SUCCESS" in volume_source
            and "Status != EFI_BUFFER_TOO_SMALL" in volume_source
            and "Type != EFI_FV_FILETYPE_FREEFORM" in volume_source
            and "FileSize > 65536" in volume_source,
            "FV reader must accept successful metadata queries and bound FREEFORM files",
        )
        require(
            "if (Status != EFI_SUCCESS) {"
            in volume_source[volume_source.index("Status = Fv->ReadSection (") :]
            and "Status = EFI_ERROR (Status) ? Status : EFI_DEVICE_ERROR;"
            in volume_source[volume_source.index("Status = Fv->ReadSection (") :],
            "FV reader must reject ReadSection warnings and return a definite failure",
        )
        require(
            "UniXNUConfigProbe (10, Config->EntryCount != 0);" in config_source
            and config_source.index("UniXNUConfigProbe (10, Config->EntryCount != 0);")
            < config_source.index("if (Config->FirmwareConfigRead)"),
            "FAT config probe must only turn green after a FAT config was parsed",
        )
        require(
            "M5 FV config read PASS" in config_source
            and 'TomlGetString (Entry, "action", ""), "exit"' in config_source
            and 'TomlGetString (Entry, "action", ""), "reset"' not in config_source
            and 'TomlGetString (Entry, "action", ""), "shutdown"' not in config_source,
            "FV diagnostic action must be a read-only exit",
        )
    require(
        "UniXNUReadFileWithProgress (" in internal_source,
        "detailed file-read declaration is missing",
    )
    for fragment, description in (
        ("UniXNUReadFileHandleProtocol", "HandleProtocol step"),
        ("UniXNUReadFileOpenVolume", "OpenVolume step"),
        ("UniXNUReadFileOpenPath", "Root->Open step"),
        ("UniXNUReadFileGetInfo", "GetInfo step"),
        ("UniXNUReadFileRead", "Read step"),
    ):
        require(fragment in internal_source, f"detail probe is missing {description}")
        require(fragment in volume_source, f"reader does not report {description}")

    ordered(
        volume_source,
        (
            ("SimpleFileSystem HandleProtocol", "&gEfiSimpleFileSystemProtocolGuid"),
            ("OpenVolume", "Fs->OpenVolume (Fs, &Root)"),
            ("Root->Open", "Root->Open (Root, &File"),
            ("GetInfo", "File->GetInfo (File, &gEfiFileInfoGuid"),
            ("Read", "File->Read (File, &ReadSize, Data)"),
        ),
    )
    require(
        config_source.count("UniXNUConfigProbe (1, TRUE);") == 1,
        "configuration load must mark its start exactly once",
    )
    require(
        "ProbeStage = 4 + (UINTN)FailureStep;" in config_source,
        "read failures must map onto configuration stages 4-8",
    )
    for fragment, description in (
        ("UniXNUConfigProbe (2, TRUE);", "SimpleFileSystem enumeration"),
        ("UniXNUConfigProbe (3, TRUE);", "ramdisk identification"),
        ("UniXNUConfigProbe (8, TRUE);", "file contents read"),
        ("UniXNUConfigProbe (9, TRUE);", "TOML parse"),
        ("UniXNUConfigProbe (10, Config->EntryCount != 0);", "entry discovery"),
        ("RamDiskSeen = (PayloadVolume != NULL);", "passed payload volume presence"),
        ("Loaded = TryVolume (Config, PayloadVolume, TRUE);", "prioritized passed ramdisk read"),
    ):
        require(fragment in config_source, f"configuration probe is missing {description}")
    require(
        "IN  EFI_HANDLE  PayloadVolume," in internal_source
        and "IN  EFI_HANDLE  PayloadVolume," in config_source,
        "payload-handle config parameter declaration/definition is missing",
    )
    for forbidden, description in (
        ("IsRamDiskVolume (", "duplicate ramdisk classifier"),
        ("mRamDiskVendorGuid", "duplicate ramdisk GUID"),
    ):
        require(
            forbidden not in config_source,
            f"configuration probe still has {description}",
        )
    for fragment, description in (
        ("PaintConfigProbe ();", "configuration probe painter"),
        ("Colour.Green    = 0xFF;", "passing-stage colour"),
        ("Colour.Red      = 0xFF;", "failing-stage colour"),
        ("Y          = Height / 16 + Gap;", "configuration row placement"),
        ("gBS->Stall (CONFIG_PROBE_SETTLE_US);", "configuration-stage settle delay"),
    ):
        require(fragment in probe_source, f"configuration probe is missing {description}")

    files = {
        "application": application,
        "boot": boot,
        "main": main,
        "config": config,
        "header": header,
        "library": library,
        "probe": probe,
        "internal": internal,
        "volume": volume,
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
            "stage_5_protocol_lookup": "up to three passes: scan BlockIo handles whose DevicePath contains the ramdisk vendor node, classify LogicalPartition children, connect matching handles, re-enumerate, and return the first handle carrying SimpleFileSystem",
            "runtime_log_fields": [
                "BlockIo enumeration EFI_STATUS",
                "BlockIo handle count",
                "ramdisk parent and partition-child match count",
                "matching LogicalPartition child count",
                "last matching-handle DiskIo EFI_STATUS",
                "connection pass count and last ConnectController EFI_STATUS",
                "selected SimpleFileSystem handle",
                "last same-handle SimpleFileSystem EFI_STATUS",
                "runtime FDT initrd start and byte length",
                "runtime DiskIo-read FAT BPB bytes per sector, total sectors and boot signature",
                "runtime BlockIo LastBlock and initrd start plus byte length in compact menu notice",
            ],
        },
        "config_probe": {
            "stage_count": len(CONFIG_STAGES),
            "stage_order": list(CONFIG_STAGES),
            "settle_microseconds": CONFIG_SETTLE_US,
            "panel": "ten cumulative blocks below the top edge; pass is green, failure is red",
            "ramdisk_handle_lookup": "same handle returned by payload probe and passed to configuration load",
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
