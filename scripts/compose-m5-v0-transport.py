#!/usr/bin/env python3
"""Repack the verified M5 UEFI v4 boot image as an Android boot header v0 image."""

import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys

PAGE_SIZE = 4096
V4_HEADER_SIZE = 1584
V4_SIGNATURE_SIZE = 4096
V0_HEADER_SIZE = 1632
BOOT_MAGIC = b"ANDROID!"

# The stock muyu vendor_boot images use these exact physical load addresses.
KERNEL_ADDRESS = 0x00008000
RAMDISK_ADDRESS = 0x01000000
TAGS_ADDRESS = 0x01E00000

EXPECTED_KERNEL_BYTES = 3_044_381
EXPECTED_KERNEL_SHA256 = "863acf7fea063e5624ad118da783336a1c29be9b541145f36cf80222bab1477a"
EXPECTED_PAYLOAD_BYTES = 98_566_144
EXPECTED_PAYLOAD_SHA256 = "5fe7006a10d40c55fdabaf2480996fcb97ac91c1ce00ec55c01bb699bf227816"

V0_HEADER = struct.Struct("<8s10I16s512s32s1024s")


def align(value, boundary=PAGE_SIZE):
    return (value + boundary - 1) // boundary * boundary


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def read_v4(path):
    image = path.read_bytes()
    if len(image) < PAGE_SIZE or image[:8] != BOOT_MAGIC:
        raise ValueError(f"{path}: no Android boot magic")

    kernel_bytes, ramdisk_bytes = struct.unpack_from("<II", image, 8)
    os_version = struct.unpack_from("<I", image, 16)[0]
    header_bytes = struct.unpack_from("<I", image, 20)[0]
    header_version = struct.unpack_from("<I", image, 40)[0]
    signature_bytes = struct.unpack_from("<I", image, 1580)[0]
    if (header_bytes, header_version, signature_bytes) != (
        V4_HEADER_SIZE,
        4,
        V4_SIGNATURE_SIZE,
    ):
        raise ValueError(
            f"{path}: expected Android v4/{V4_HEADER_SIZE} with a "
            f"{V4_SIGNATURE_SIZE}-byte signature area"
        )

    kernel_start = PAGE_SIZE
    kernel_end = kernel_start + kernel_bytes
    ramdisk_start = align(kernel_end)
    ramdisk_end = ramdisk_start + ramdisk_bytes
    signature_start = align(ramdisk_end)
    expected_bytes = signature_start + V4_SIGNATURE_SIZE
    if (
        kernel_end > len(image)
        or ramdisk_end > len(image)
        or len(image) != expected_bytes
    ):
        raise ValueError(f"{path}: image length does not match its v4 header")
    if image[kernel_end:ramdisk_start] != bytes(ramdisk_start - kernel_end):
        raise ValueError(f"{path}: kernel padding is not zero-filled")
    if image[ramdisk_end:signature_start] != bytes(signature_start - ramdisk_end):
        raise ValueError(f"{path}: ramdisk padding is not zero-filled")
    if image[signature_start:] != bytes(V4_SIGNATURE_SIZE):
        raise ValueError(f"{path}: v4 signature area is not unsigned zero-filled data")

    cmdline = image[44:44 + 1536]
    if cmdline != bytes(len(cmdline)):
        raise ValueError(f"{path}: unexpected non-empty v4 command line")

    return {
        "image": image,
        "kernel": image[kernel_start:kernel_end],
        "ramdisk": image[ramdisk_start:ramdisk_end],
        "kernel_offset": kernel_start,
        "ramdisk_offset": ramdisk_start,
        "signature_offset": signature_start,
        "os_version": os_version,
    }


def validate_payload(payload):
    if len(payload) != EXPECTED_PAYLOAD_BYTES or len(payload) % PAGE_SIZE:
        raise ValueError(
            f"payload must be exactly {EXPECTED_PAYLOAD_BYTES} page-aligned bytes"
        )
    if sha256(payload) != EXPECTED_PAYLOAD_SHA256:
        raise ValueError("payload SHA-256 differs from the verified M5 FAT image")
    if payload[510:512] != b"\x55\xaa":
        raise ValueError("payload has no FAT boot-sector signature")

    bytes_per_sector = struct.unpack_from("<H", payload, 11)[0]
    total16 = struct.unpack_from("<H", payload, 19)[0]
    total32 = struct.unpack_from("<I", payload, 32)[0]
    total_sectors = total16 or total32
    if bytes_per_sector != 512 or total_sectors * bytes_per_sector != len(payload):
        raise ValueError("payload FAT geometry does not cover the complete image")
    return {
        "bytes_per_sector": bytes_per_sector,
        "total_sectors": total_sectors,
        "signature": payload[510:512].hex(),
    }


def boot_image_id(kernel, ramdisk):
    image_id = hashlib.sha1()
    image_id.update(kernel)
    image_id.update(struct.pack("<I", len(kernel)))
    image_id.update(ramdisk)
    image_id.update(struct.pack("<I", len(ramdisk)))
    image_id.update(struct.pack("<I", 0))
    return image_id.digest()


def compose(v4_path, payload_path, output_path, report_path):
    v4 = read_v4(v4_path)
    kernel = v4["kernel"]
    payload = payload_path.read_bytes()
    if len(kernel) != EXPECTED_KERNEL_BYTES or sha256(kernel) != EXPECTED_KERNEL_SHA256:
        raise ValueError("v4 kernel field differs from the verified M5 UEFI BootShim")
    if v4["ramdisk"] != payload:
        raise ValueError("v4 ramdisk and payload input are not byte-identical")
    fat = validate_payload(payload)

    image_id = boot_image_id(kernel, payload)
    header = V0_HEADER.pack(
        BOOT_MAGIC,
        len(kernel),
        KERNEL_ADDRESS,
        len(payload),
        RAMDISK_ADDRESS,
        0,
        0,
        TAGS_ADDRESS,
        PAGE_SIZE,
        0,
        v4["os_version"],
        b"",
        b"",
        image_id,
        b"",
    )
    if len(header) != V0_HEADER_SIZE:
        raise ValueError("internal v0 header size mismatch")

    kernel_offset = PAGE_SIZE
    ramdisk_offset = kernel_offset + align(len(kernel))
    output = bytearray(header)
    output.extend(bytes(PAGE_SIZE - len(output)))
    output.extend(kernel)
    output.extend(bytes(align(len(kernel)) - len(kernel)))
    output.extend(payload)
    output.extend(bytes(align(len(payload)) - len(payload)))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(output)

    check = output_path.read_bytes()
    if check[:8] != BOOT_MAGIC:
        raise ValueError("output has no Android boot magic")
    (
        _,
        check_kernel_bytes,
        check_kernel_address,
        check_ramdisk_bytes,
        check_ramdisk_address,
        check_second_bytes,
        check_second_address,
        check_tags_address,
        check_page_size,
        check_header_version,
        check_os_version,
        check_board,
        check_cmdline,
        check_image_id,
        check_extra_cmdline,
    ) = V0_HEADER.unpack_from(check)
    if (
        check_kernel_bytes,
        check_kernel_address,
        check_ramdisk_bytes,
        check_ramdisk_address,
        check_second_bytes,
        check_second_address,
        check_tags_address,
        check_page_size,
        check_header_version,
        check_os_version,
    ) != (
        len(kernel),
        KERNEL_ADDRESS,
        len(payload),
        RAMDISK_ADDRESS,
        0,
        0,
        TAGS_ADDRESS,
        PAGE_SIZE,
        0,
        v4["os_version"],
    ):
        raise ValueError("output v0 header geometry differs from the expected layout")
    if check_board.strip(b"\0") or check_cmdline.strip(b"\0") or check_extra_cmdline.strip(b"\0"):
        raise ValueError("output v0 text fields are not empty")
    if check_image_id[:20] != image_id or check_image_id[20:] != bytes(12):
        raise ValueError("output v0 SHA-1 image ID differs")
    if check[kernel_offset:kernel_offset + len(kernel)] != kernel:
        raise ValueError("output kernel field did not round-trip")
    if check[ramdisk_offset:ramdisk_offset + len(payload)] != payload:
        raise ValueError("output payload field did not round-trip")

    report = {
        "schema": 1,
        "status": "pass",
        "purpose": "RAM-only Android boot v0 transport for the verified M5 UEFI payload",
        "source_v4": {
            "path": str(v4_path.resolve()),
            "bytes": len(v4["image"]),
            "sha256": sha256(v4["image"]),
            "kernel_offset": v4["kernel_offset"],
            "kernel_bytes": len(kernel),
            "kernel_sha256": sha256(kernel),
            "ramdisk_offset": v4["ramdisk_offset"],
            "ramdisk_bytes": len(v4["ramdisk"]),
            "ramdisk_sha256": sha256(v4["ramdisk"]),
            "signature_offset": v4["signature_offset"],
            "signature_bytes": V4_SIGNATURE_SIZE,
        },
        "payload": {
            "path": str(payload_path.resolve()),
            "bytes": len(payload),
            "sha256": sha256(payload),
            **fat,
        },
        "v0_geometry": {
            "header_bytes": V0_HEADER_SIZE,
            "page_bytes": PAGE_SIZE,
            "header_version": 0,
            "kernel_offset": kernel_offset,
            "kernel_address": hex(KERNEL_ADDRESS),
            "kernel_bytes": len(kernel),
            "ramdisk_offset": ramdisk_offset,
            "ramdisk_address": hex(RAMDISK_ADDRESS),
            "ramdisk_bytes": len(payload),
            "tags_address": hex(TAGS_ADDRESS),
            "signature_bytes": 0,
            "image_id_sha1": image_id.hex(),
        },
        "output": {
            "path": str(output_path.resolve()),
            "bytes": len(check),
            "sha256": sha256(check),
        },
        "verification": {
            "source_v4_geometry": True,
            "kernel_field_identity": True,
            "payload_fat_geometry": True,
            "payload_round_trip": True,
            "v0_header_round_trip": True,
            "v0_image_id": True,
        },
        "safety": {
            "partition_written": False,
            "device_boot_sent": False,
            "hardware_tested": False,
        },
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--v4", required=True, type=Path)
    parser.add_argument("--payload", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    try:
        report = compose(args.v4, args.payload, args.output, args.report)
    except (OSError, ValueError, struct.error) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
