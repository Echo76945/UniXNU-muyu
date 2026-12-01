#!/usr/bin/env python3
"""Verify the pinned DarwinBoot stage-probe patch and checkpoint order."""

import argparse
import hashlib
import json
from pathlib import Path


STAGES = (
    "kernel read and parsed",
    "device tree and sidecars validated",
    "memory window populated",
    "final memory map prepared",
)


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def ordered(source, anchors):
    positions = []
    cursor = 0
    for name, anchor in anchors:
        position = source.find(anchor, cursor)
        require(position >= 0, f"missing or out-of-order anchor: {name}")
        positions.append(position)
        cursor = position + len(anchor)
    return positions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path, help="patched DarwinBoot checkout")
    parser.add_argument("--json", type=Path, help="write a machine-readable report")
    args = parser.parse_args()

    checkout = args.checkout.resolve()
    driver = checkout / "DarwinBootPkg/Driver/DarwinBoot.c"
    readme = checkout / "README.md"
    require(driver.is_file(), f"missing driver source: {driver}")
    require(readme.is_file(), f"missing driver README: {readme}")
    source = driver.read_text(encoding="utf-8")
    documentation = readme.read_text(encoding="utf-8")

    require(
        source.count("#define STAGE_PROBE_COUNT       4") == 1,
        "the probe must define exactly four stages",
    )
    require(
        source.count("#define STAGE_PROBE_SETTLE_US   250000") == 1,
        "the probe settle interval is missing",
    )
    helper = source.find(
        "StageProbeMark (\n"
        "  IN CONST UINT64  Video[6],\n"
        "  IN UINTN         Stage\n"
    )
    require(helper >= 0, "StageProbeMark implementation is missing")
    for fragment, description in (
        ("(Video[0] == 0)", "framebuffer-base guard"),
        ("(RowPixels < Width)", "row-width guard"),
        ("FrameBuffer[Pixel + Column] = Colour;", "framebuffer store"),
        ("Colour = (Index < Stage) ? 0xFF00FF00 : 0xFF202020;", "reached-block colour"),
        ("MemoryFence ();", "store fence"),
        ("gBS->Stall (STAGE_PROBE_SETTLE_US);", "settle delay"),
    ):
        require(fragment in source[helper:], f"missing probe {description}")

    boot = source.find(
        "STATIC\n"
        "EFI_STATUS\n"
        "EFIAPI\n"
        "Boot (\n"
    )
    require(boot >= 0, "Boot function is missing")
    tail = source[boot:]
    require(
        tail.count("Status = ReadBootVideo (Video);") == 1,
        "Boot must acquire GOP video exactly once",
    )

    ordered(
        tail,
        (
            ("GOP video", "Status = ReadBootVideo (Video);"),
            ("dark block baseline", "StageProbeMark (Video, 0);"),
            ("kernel read", "Status = ReadFile (Root, Request->KernelPath"),
            ("kernel parsed", "Status = ParseKernel (Image, ImageSize, &Kernel);"),
            ("stage 1", "StageProbeMark (Video, 1);"),
            ("stage 2", "StageProbeMark (Video, 2);"),
            ("window populated", "Root->Close (Root); Root = NULL;"),
            ("stage 3", "StageProbeMark (Video, 3);"),
            ("stage 4", "StageProbeMark (Video, 4);"),
            ("ExitBootServices loop", "for (Attempt = 0; Attempt < 3; Attempt++) {"),
        ),
    )

    require(
        "four persistent blocks along the bottom edge" in documentation,
        "README does not describe the bottom-edge stage blocks",
    )
    require(
        "top green bar" in documentation,
        "README does not preserve the DarwinEnter green-bar meaning",
    )
    require(
        "Four dark-gray blocks" in documentation,
        "README does not describe the pre-kernel dark-block baseline",
    )

    report = {
        "schema": 1,
        "status": "pass",
        "driver": str(driver),
        "driver_sha256": hashlib.sha256(driver.read_bytes()).hexdigest(),
        "stage_count": len(STAGES),
        "stage_order": list(STAGES),
        "settle_microseconds": 250000,
        "handoff_marker": "top green bar in DarwinEnter",
    }
    text = json.dumps(report, indent=2) + "\n"
    if args.json is not None:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(text, encoding="utf-8")
    print(text, end="")


if __name__ == "__main__":
    main()
