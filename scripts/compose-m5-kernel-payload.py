#!/usr/bin/env python3
"""Insert a verified FAT payload into the reserved kernel-image transport span."""

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import struct
import sys
import zlib

PAGE_SIZE = 4096
HEADER_SIZE = 1584
SIGNATURE_SIZE = 4096
PAYLOAD_BASE = 0xA8000000
PAYLOAD_BYTES = 94 * 1024 * 1024
FD_BASE = 0xA7100000
FD_BYTES = 3 * 1024 * 1024


def align(value, boundary=PAGE_SIZE):
    return (value + boundary - 1) // boundary * boundary


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def parse_v4(image, label):
    if len(image) < PAGE_SIZE or image[:8] != b"ANDROID!":
        raise ValueError(f"{label} has no Android boot magic")
    kernel_bytes, ramdisk_bytes = struct.unpack_from("<II", image, 8)
    header_bytes = struct.unpack_from("<I", image, 20)[0]
    version = struct.unpack_from("<I", image, 40)[0]
    signature_bytes = struct.unpack_from("<I", image, 1580)[0]
    if (header_bytes, version, signature_bytes, ramdisk_bytes) != (
        HEADER_SIZE, 4, SIGNATURE_SIZE, 0
    ):
        raise ValueError(f"{label} has unsupported Android v{version} geometry")
    kernel_start = PAGE_SIZE
    kernel_end = kernel_start + kernel_bytes
    signature_start = align(kernel_end)
    if kernel_end > len(image) or len(image) != signature_start + signature_bytes:
        raise ValueError(f"{label} length does not match its v4 header")
    if image[kernel_end:signature_start] != bytes(signature_start - kernel_end):
        raise ValueError(f"{label} kernel padding is not zero-filled")
    if image[signature_start:] != bytes(signature_bytes):
        raise ValueError(f"{label} signature area is not the expected unsigned zero area")
    return image[kernel_start:kernel_end], image[:PAGE_SIZE]


def validate_fat(payload):
    if len(payload) != PAYLOAD_BYTES or len(payload) % PAGE_SIZE:
        raise ValueError(f"payload must be exactly {PAYLOAD_BYTES} page-aligned bytes")
    if payload[510:512] != b"\x55\xaa":
        raise ValueError("payload has no FAT boot-sector signature")
    bytes_per_sector = struct.unpack_from("<H", payload, 11)[0]
    total16 = struct.unpack_from("<H", payload, 19)[0]
    total32 = struct.unpack_from("<I", payload, 32)[0]
    sectors = total16 or total32
    if bytes_per_sector != 512 or sectors * bytes_per_sector != len(payload):
        raise ValueError("payload FAT geometry does not cover the complete image")
    return {
        "bytes_per_sector": bytes_per_sector,
        "total_sectors": sectors,
        "signature": payload[510:512].hex(),
    }


def compose(template_path, payload_path, fd_path, report_path, output_path):
    template = template_path.read_bytes()
    payload = payload_path.read_bytes()
    firmware = fd_path.read_bytes()
    if len(firmware) != FD_BYTES or sha256(firmware) == "":
        raise ValueError("firmware volume has an unexpected size")
    fat = validate_fat(payload)
    boot_report = json.loads(report_path.read_text(encoding="utf-8"))
    if boot_report.get("hardware_tested") is not False:
        raise ValueError("template must not claim hardware-tested status")
    if boot_report.get("fd_sha256") != sha256(firmware):
        raise ValueError("firmware volume does not match boot.json")
    if boot_report.get("transport_payload_bytes") != PAYLOAD_BYTES:
        raise ValueError("template was not built with the exact payload transport span")
    kernel, header = parse_v4(template, "template boot image")
    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    expanded = decompressor.decompress(kernel) + decompressor.flush()
    if not decompressor.eof or decompressor.unconsumed_tail:
        raise ValueError("template gzip kernel field is incomplete")
    suffix = decompressor.unused_data
    if len(suffix) < 40 or suffix[:4] != b"\xd0\x0d\xfe\xed":
        raise ValueError("template has no appended FDT")
    fdt_bytes = struct.unpack_from(">I", suffix, 4)[0]
    if fdt_bytes < 40 or fdt_bytes > len(suffix):
        raise ValueError("template FDT size is invalid")
    if suffix[fdt_bytes:] != (
        b"M5TAIL01" + struct.pack("<II", 32, 1) + b"M5HEAD01" + b"M5END001"
    ):
        raise ValueError("template tail-probe record differs from the verified record")
    if b"M5TAIL-PROBE-20261204\0" not in suffix[:fdt_bytes]:
        raise ValueError("template FDT does not carry the selected probe identity")

    expected_expanded = int(boot_report["shim_bytes"]) + FD_BYTES + PAYLOAD_BYTES
    if len(expanded) != expected_expanded:
        raise ValueError("template expanded length does not match BootShim + FD + payload")
    fd_start = int(boot_report["shim_bytes"])
    payload_start = fd_start + FD_BYTES
    if expanded[fd_start:payload_start] != firmware:
        raise ValueError("template FD span differs from the authenticated firmware volume")
    if expanded[payload_start:] != bytes(PAYLOAD_BYTES):
        raise ValueError("template payload span is not an all-zero placeholder")
    if struct.unpack_from("<QQ", expanded, 8) != (FD_BASE, expected_expanded):
        raise ValueError("ARM64 Image header does not cover the exact transport span")

    expanded = expanded[:payload_start] + payload
    packed_kernel = gzip.compress(expanded, mtime=0) + suffix
    struct.pack_into("<I", header, 8, len(packed_kernel))
    signature_start = align(PAGE_SIZE + len(packed_kernel))
    output = bytearray(header)
    output.extend(packed_kernel)
    output.extend(bytes(signature_start - len(output)))
    output.extend(bytes(SIGNATURE_SIZE))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(output)
    check_kernel, _ = parse_v4(output, "composed boot image")
    check = zlib.decompressobj(16 + zlib.MAX_WBITS)
    check_expanded = check.decompress(check_kernel) + check.flush()
    if not check.eof or check.unused_data != suffix:
        raise ValueError("composed kernel/FDT boundary did not round-trip")
    if check_expanded != expanded or check_expanded[payload_start:] != payload:
        raise ValueError("composed payload span did not round-trip byte-for-byte")

    report = {
        "schema": 1,
        "status": "pass",
        "purpose": "RAM-only Android boot image carrying the UniXNU FAT in the kernel-image span",
        "template": {"path": str(template_path.resolve()), "sha256": sha256(template)},
        "firmware": {"path": str(fd_path.resolve()), "bytes": len(firmware), "sha256": sha256(firmware)},
        "payload": {"path": str(payload_path.resolve()), "bytes": len(payload), "sha256": sha256(payload), **fat},
        "transport": {"base": hex(PAYLOAD_BASE), "end": hex(PAYLOAD_BASE + PAYLOAD_BYTES), "bytes": PAYLOAD_BYTES, "arm64_image_size": len(expanded)},
        "output": {"path": str(output_path.resolve()), "bytes": len(output), "sha256": sha256(output)},
        "verification": {"template_zero_span": True, "fd_identity": True, "fat_geometry": True, "gzip_fdt_boundary": True, "payload_round_trip": True},
        "safety": {"partition_written": False, "device_boot_sent": False, "hardware_tested": False},
    }
    output_path.with_suffix(output_path.suffix + ".json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--template", required=True, type=Path)
    parser.add_argument("--payload", required=True, type=Path)
    parser.add_argument("--fd", required=True, type=Path)
    parser.add_argument("--boot-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        report = compose(args.template, args.payload, args.fd, args.boot_report, args.output)
    except (OSError, ValueError, KeyError, struct.error) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
