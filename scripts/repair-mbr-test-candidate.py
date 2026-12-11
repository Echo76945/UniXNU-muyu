#!/usr/bin/env python3
"""Build a RAM-only candidate that disables false MBR detection in a FAT volume."""

import argparse
import hashlib
import json
import struct
from pathlib import Path


SECTOR_SIZE = 512
MBR_SIGNATURE = b"\x55\xaa"
PARTITION_ENTRY_OFFSET = 446
PARTITION_TABLE_END = 510
EXPECTED_FAKE_ENTRY = bytes.fromhex("800001000c0f3fbe0000000010f00200")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payload", type=Path, required=True)
    parser.add_argument("--boot", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--expected-payload-sha256", required=True)
    parser.add_argument("--expected-boot-sha256", required=True)
    parser.add_argument("--ramdisk-offset", type=lambda value: int(value, 0), required=True)
    args = parser.parse_args()

    payload_source = args.payload.read_bytes()
    boot_source = args.boot.read_bytes()
    payload_hash = sha256(payload_source)
    boot_hash = sha256(boot_source)
    if payload_hash != args.expected_payload_sha256.lower():
        raise SystemExit(f"payload SHA-256 mismatch: {payload_hash}")
    if boot_hash != args.expected_boot_sha256.lower():
        raise SystemExit(f"boot SHA-256 mismatch: {boot_hash}")
    if args.out_dir.exists():
        raise SystemExit(f"refusing to overwrite existing output directory: {args.out_dir}")
    if (len(payload_source) % SECTOR_SIZE) != 0:
        raise SystemExit("payload size is not a whole number of 512-byte sectors")
    if payload_source[510:512] != MBR_SIGNATURE:
        raise SystemExit("payload does not have an MBR signature")

    sector_count = len(payload_source) // SECTOR_SIZE
    bps = struct.unpack_from("<H", payload_source, 11)[0]
    total16 = struct.unpack_from("<H", payload_source, 19)[0]
    total32 = struct.unpack_from("<I", payload_source, 32)[0]
    bpb_sector_count = total16 or total32
    if bps != SECTOR_SIZE or bpb_sector_count != sector_count:
        raise SystemExit(
            f"FAT BPB geometry mismatch: bytes/sector={bps}, "
            f"BPB sectors={bpb_sector_count}, image sectors={sector_count}"
        )

    boot_code_tail = payload_source[PARTITION_ENTRY_OFFSET:PARTITION_TABLE_END]
    first_fake_entry = boot_code_tail[:16]
    boot_flag, _, partition_type, _, start_lba, fake_partition_sectors = struct.unpack(
        "<B3sB3sII", first_fake_entry
    )
    if first_fake_entry != EXPECTED_FAKE_ENTRY:
        raise SystemExit("unexpected boot-sector bytes at offset 446; refusing to modify them")
    if boot_flag != 0x80 or partition_type != 0x0C or start_lba != 0:
        raise SystemExit("false-MBR signature no longer matches the observed FAT boot code")
    if fake_partition_sectors != sector_count + 16:
        raise SystemExit("fake partition length no longer has the observed 16-sector overrun")

    payload_fixed = bytearray(payload_source)
    payload_fixed[PARTITION_ENTRY_OFFSET:PARTITION_TABLE_END] = bytes(
        PARTITION_TABLE_END - PARTITION_ENTRY_OFFSET
    )
    payload_fixed = bytes(payload_fixed)
    changed_offsets = [
        index
        for index, (before, after) in enumerate(zip(payload_source, payload_fixed))
        if before != after
    ]
    allowed_offsets = set(range(PARTITION_ENTRY_OFFSET, PARTITION_TABLE_END))
    if changed_offsets != sorted(allowed_offsets.intersection(changed_offsets)):
        raise SystemExit("unexpected payload byte changes outside legacy boot-code table")
    if not changed_offsets or not set(changed_offsets).issubset(allowed_offsets):
        raise SystemExit(f"unexpected payload changes at offsets: {changed_offsets}")
    if any(payload_fixed[PARTITION_ENTRY_OFFSET:PARTITION_TABLE_END]):
        raise SystemExit("false MBR table was not neutralized")

    ramdisk_end = args.ramdisk_offset + len(payload_source)
    if ramdisk_end > len(boot_source):
        raise SystemExit("payload ramdisk range exceeds the input boot image")
    if boot_source[args.ramdisk_offset:ramdisk_end] != payload_source:
        raise SystemExit("input boot ramdisk does not match the verified payload")

    boot_fixed = bytearray(boot_source)
    boot_fixed[args.ramdisk_offset:ramdisk_end] = payload_fixed
    boot_fixed = bytes(boot_fixed)
    if boot_fixed[:args.ramdisk_offset] != boot_source[:args.ramdisk_offset]:
        raise SystemExit("boot image changed before the ramdisk range")
    if boot_fixed[ramdisk_end:] != boot_source[ramdisk_end:]:
        raise SystemExit("boot image changed after the ramdisk range")
    if boot_fixed[args.ramdisk_offset:ramdisk_end] != payload_fixed:
        raise SystemExit("output boot ramdisk differs from the corrected payload")

    args.out_dir.mkdir(parents=True, exist_ok=False)
    payload_output = args.out_dir / "muyu-entry-reset-payload-false-mbr-neutralized.img"
    boot_output = args.out_dir / "muyu-entry-reset-false-mbr-neutralized.img"
    report_output = args.out_dir / "verification.json"
    payload_output.write_bytes(payload_fixed)
    boot_output.write_bytes(boot_fixed)
    report = {
        "schema": 1,
        "status": "pass",
        "purpose": "RAM-only boot candidate; no device partition is written",
        "source_payload": {
            "path": str(args.payload.resolve()),
            "bytes": len(payload_source),
            "sha256": payload_hash,
        },
        "fixed_payload": {
            "path": str(payload_output.resolve()),
            "bytes": len(payload_fixed),
            "sha256": sha256(payload_fixed),
        },
        "source_boot": {
            "path": str(args.boot.resolve()),
            "bytes": len(boot_source),
            "sha256": boot_hash,
        },
        "candidate_boot": {
            "path": str(boot_output.resolve()),
            "bytes": len(boot_fixed),
            "sha256": sha256(boot_fixed),
            "ramdisk_offset": args.ramdisk_offset,
            "ramdisk_bytes": len(payload_fixed),
        },
        "fat_geometry": {
            "bytes_per_sector": bps,
            "image_sectors": sector_count,
            "bpb_sectors": bpb_sector_count,
            "partition_type": partition_type,
            "partition_start_lba": start_lba,
            "misread_boot_code_partition_sectors": fake_partition_sectors,
            "fake_entry_last_lba": fake_partition_sectors - 1,
            "media_last_lba": sector_count - 1,
            "fake_entry_overrun_sectors": fake_partition_sectors - sector_count,
            "neutralized_partition_records": True,
        },
        "payload_change": {
            "changed_byte_offsets": changed_offsets,
            "changed_bytes": len(changed_offsets),
            "scope": "legacy boot-code / false partition-table bytes 446-509 only",
        },
        "safety": {
            "partition_written": False,
            "flash_or_erase_performed": False,
            "device_command_performed": False,
        },
    }
    report_output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
