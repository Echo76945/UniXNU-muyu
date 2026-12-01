#!/usr/bin/env python3
"""Verify the Mu-Silicium SEC to DXE device-tree handoff patch."""

import argparse
import hashlib
import json
from pathlib import Path


ENTRY_ARG_GUID = "DAEE82E6-8090-4E72-BFB9-78C13CD4E359"
ENTRY_ARG_SYMBOL = "gSecEntryArg0"
ENTRY_ARG_HOB_SYMBOL = "gSiliciumEntryArgHobGuid"
CACHE_HELPER = "SecCleanInvalidateDataCacheAll"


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
    helper = checkout / "Silicon/Silicium/SiliciumPkg/Sec/AArch64/Helper.S"
    entry = checkout / "Silicon/Silicium/SiliciumPkg/Sec/AArch64/ModuleEntryPoint.S"
    sec = checkout / "Silicon/Silicium/SiliciumPkg/Sec/Sec.c"
    sec_inf = checkout / "Silicon/Silicium/SiliciumPkg/Sec/Sec.inf"
    package_dec = checkout / "Silicon/Silicium/SiliciumPkg/SiliciumPkg.dec"
    for path in (helper, entry, sec, sec_inf, package_dec):
        require(path.is_file(), f"missing patched source: {path}")

    helper_source = helper.read_text(encoding="utf-8")
    entry_source = entry.read_text(encoding="utf-8")
    sec_source = sec.read_text(encoding="utf-8")
    sec_inf_source = sec_inf.read_text(encoding="utf-8")
    package_dec_source = package_dec.read_text(encoding="utf-8")

    ordered(
        entry_source,
        (
            ("select SP_ELx", "msr   SPSel, #1"),
            ("preserve incoming x0", "mov   x20, x0"),
            (
                "clean inherited cache lines",
                "bl    ASM_PFX (SecCleanInvalidateDataCacheAll)",
            ),
            ("restore incoming x0", "mov   x0, x20"),
            ("entry slot address", "adr   x1, ASM_PFX (gSecEntryArg0)"),
            ("store incoming x0", "str   x0, [x1]"),
            ("platform assembly initialization", "bl    ASM_PFX (PlatformAssemblyInitialize)"),
            ("SecEntry address", "ldr   x0, =ASM_PFX (SecEntry)"),
            ("SecEntry call", "blr   x0"),
        ),
    )
    require(
        f"ASM_PFX ({ENTRY_ARG_SYMBOL}):" in entry_source,
        "entry assembly does not define the saved x0 slot",
    )

    ordered(
        helper_source,
        (
            ("cache helper", f"ASM_FUNC ({CACHE_HELPER})"),
            ("data memory barrier", "dmb   sy"),
            ("cache level register", "mrs   x0, clidr_el1"),
            ("cache line invalidate", "dc    cisw, x11"),
            ("data synchronization", "dsb   sy"),
            ("instruction synchronization", "isb"),
        ),
    )
    require(
        f"ASM_PFX ({CACHE_HELPER})" in entry_source,
        "entry assembly does not call the cache helper",
    )

    for fragment, description in (
        ("extern UINT64  gSecEntryArg0;", "saved entry-argument symbol"),
        (
            f"extern VOID  {CACHE_HELPER} (VOID);",
            "cache helper declaration",
        ),
        ("UINT64  EntryArg;", "local entry-argument value"),
        ("EntryArg = gSecEntryArg0;", "entry-argument load"),
        (
            "BuildGuidDataHob (&gSiliciumEntryArgHobGuid, &EntryArg, sizeof (EntryArg));",
            "entry-argument GUID-data HOB",
        ),
    ):
        require(fragment in sec_source, f"SEC source is missing {description}")

    platform_peim = sec_source.find("Status = PlatformPeim ();")
    constructors = sec_source.find("ProcessLibraryConstructorList ();", platform_peim)
    build_hob = sec_source.find("BuildGuidDataHob (&gSiliciumEntryArgHobGuid", constructors)
    decompress = sec_source.find("Status = DecompressFirstFv ();", constructors)
    require(platform_peim >= 0, "PlatformPeim call is missing")
    require(constructors > platform_peim, "library constructors precede PlatformPeim")
    require(
        constructors < build_hob < decompress,
        "entry-argument HOB must be published after constructors and before FV decompression",
    )

    sec_entry = sec_source.find("SecEntry (VOID)")
    require(sec_entry >= 0, "SecEntry definition is missing")
    ordered(
        sec_source[sec_entry:],
        (
            ("SecEntry definition", "SecEntry (VOID)"),
            ("cache cleanup", f"{CACHE_HELPER} ();"),
            ("data cache disable", "ArmDisableDataCache ();"),
            ("stack write-back invalidate", "WriteBackInvalidateDataCacheRange ((VOID *)FixedPcdGet64 (PcdCPUCoresStackBase)"),
            ("FD write-back invalidate", "WriteBackInvalidateDataCacheRange ((VOID *)FixedPcdGet64 (PcdFdBaseAddress)"),
        ),
    )
    require(
        "  InvalidateDataCacheRange ((VOID *)FixedPcdGet64 (PcdFdBaseAddress)" not in sec_source,
        "SEC still uses discard-only invalidation for the FD",
    )

    sec_guids = sec_inf_source.split("[Guids]", 1)
    require(len(sec_guids) == 2, "Sec.inf has no [Guids] section")
    require(
        f"  {ENTRY_ARG_HOB_SYMBOL}" in sec_guids[1].split("[", 1)[0],
        "Sec.inf does not declare gSiliciumEntryArgHobGuid in [Guids]",
    )
    require(
        f"{ENTRY_ARG_HOB_SYMBOL}            = {{ 0xDAEE82E6, 0x8090, 0x4E72"
        in package_dec_source,
        "SiliciumPkg.dec does not declare gSiliciumEntryArgHobGuid",
    )

    files = {
        "helper": {
            "path": str(helper),
            "sha256": sha256(helper),
        },
        "module_entry": {
            "path": str(entry),
            "sha256": sha256(entry),
        },
        "sec": {
            "path": str(sec),
            "sha256": sha256(sec),
        },
        "sec_inf": {
            "path": str(sec_inf),
            "sha256": sha256(sec_inf),
        },
        "package_dec": {
            "path": str(package_dec),
            "sha256": sha256(package_dec),
        },
    }
    report = {
        "schema": 1,
        "status": "pass",
        "source_root": str(checkout),
        "entry_argument_guid": ENTRY_ARG_GUID,
        "entry_argument_symbol": ENTRY_ARG_SYMBOL,
        "handoff": (
            "BootShim x0 -> cache-safe SEC entry slot -> post-constructor "
            "DTB GUID HOB -> DXE"
        ),
        "files": files,
    }
    text = json.dumps(report, indent=2) + "\n"
    if args.json is not None:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(text, encoding="utf-8")
    print(text, end="")


if __name__ == "__main__":
    main()
