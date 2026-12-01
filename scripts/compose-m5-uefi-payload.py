#!/usr/bin/env python3
"""Compose a verified M5 UEFI boot image with its existing payload ramdisk."""

import argparse
import hashlib
import json
from pathlib import Path
import struct


PAGE_SIZE = 4096
HEADER_SIZE = 1584
HEADER_VERSION = 4


def align(value, boundary):
    return (value + boundary - 1) // boundary * boundary


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def boot_fields(data, name):
    if len(data) < PAGE_SIZE or data[:8] != b"ANDROID!":
        raise SystemExit(f"{name} has no Android boot magic")
    kernel_size, ramdisk_size = struct.unpack_from("<II", data, 8)
    header_size = struct.unpack_from("<I", data, 20)[0]
    header_version = struct.unpack_from("<I", data, 40)[0]
    signature_size = struct.unpack_from("<I", data, 1580)[0]
    if (header_size, header_version) != (HEADER_SIZE, HEADER_VERSION):
        raise SystemExit(
            f"{name} has header v{header_version}/{header_size}, "
            f"expected v{HEADER_VERSION}/{HEADER_SIZE}"
        )
    kernel_offset = align(header_size, PAGE_SIZE)
    ramdisk_offset = align(kernel_offset + kernel_size, PAGE_SIZE)
    expected_size = align(ramdisk_offset + ramdisk_size, PAGE_SIZE) + signature_size
    if len(data) != expected_size:
        raise SystemExit(
            f"{name} geometry is {len(data)} bytes, expected {expected_size}"
        )
    return {
        "kernel_size": kernel_size,
        "ramdisk_size": ramdisk_size,
        "kernel_offset": kernel_offset,
        "ramdisk_offset": ramdisk_offset,
        "signature_size": signature_size,
    }


def compose(template_boot, uefi_boot, payload, output):
    template = template_boot.read_bytes()
    firmware = uefi_boot.read_bytes()
    ramdisk = payload.read_bytes()
    template_fields = boot_fields(template, "template boot image")
    firmware_fields = boot_fields(firmware, "UEFI boot image")

    if template_fields["ramdisk_size"] != len(ramdisk):
        raise SystemExit(
            "payload size differs from the verified template ramdisk: "
            f"{len(ramdisk)} != {template_fields['ramdisk_size']}"
        )
    if template[template_fields["ramdisk_offset"]:
                template_fields["ramdisk_offset"] + template_fields["ramdisk_size"]] != ramdisk:
        raise SystemExit("template ramdisk is not byte-identical to the payload")
    if firmware_fields["ramdisk_size"] != 0:
        raise SystemExit("new UEFI boot image unexpectedly already contains a ramdisk")
    if firmware_fields["kernel_size"] == 0:
        raise SystemExit("new UEFI boot image has an empty kernel field")
    if template_fields["signature_size"] != firmware_fields["signature_size"]:
        raise SystemExit("template and UEFI boot image signature sizes differ")

    template_header = template[:HEADER_SIZE]
    firmware_header = firmware[:HEADER_SIZE]
    differing = [
        offset
        for offset, (old, new) in enumerate(zip(template_header, firmware_header, strict=True))
        if old != new and not 8 <= offset < 16
    ]
    if differing:
        raise SystemExit(
            "template and UEFI boot headers differ outside kernel/ramdisk sizes: "
            f"{differing[:8]}"
        )

    header = bytearray(firmware[:PAGE_SIZE])
    struct.pack_into("<I", header, 12, len(ramdisk))
    kernel_start = firmware_fields["kernel_offset"]
    kernel = firmware[
        kernel_start:kernel_start + firmware_fields["kernel_size"]
    ]
    ramdisk_offset = align(
        firmware_fields["kernel_offset"] + firmware_fields["kernel_size"],
        PAGE_SIZE,
    )
    signature_size = firmware_fields["signature_size"]
    data = bytearray(header)
    data.extend(kernel)
    data.extend(bytes(align(len(data), PAGE_SIZE) - len(data)))
    if len(data) != ramdisk_offset:
        raise SystemExit("computed ramdisk offset differs from firmware geometry")
    data.extend(ramdisk)
    data.extend(bytes(align(len(data), PAGE_SIZE) - len(data)))
    data.extend(bytes(signature_size))

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(data)
    fields = boot_fields(bytes(data), "composed boot image")
    if fields["ramdisk_size"] != len(ramdisk):
        raise SystemExit("composed image ramdisk size does not match the payload")
    if data[fields["ramdisk_offset"]:fields["ramdisk_offset"] + len(ramdisk)] != ramdisk:
        raise SystemExit("composed image ramdisk does not match the payload")

    return {
        "schema": 1,
        "purpose": "compose new M5 firmware field with verified payload ramdisk",
        "template_boot": {
            "path": str(template_boot),
            "bytes": len(template),
            "sha256": sha256(template),
        },
        "uefi_boot": {
            "path": str(uefi_boot),
            "bytes": len(firmware),
            "sha256": sha256(firmware),
            "kernel_field_bytes": firmware_fields["kernel_size"],
            "kernel_field_sha256": sha256(kernel),
        },
        "payload": {
            "path": str(payload),
            "bytes": len(ramdisk),
            "sha256": sha256(ramdisk),
        },
        "output": {
            "path": str(output),
            "bytes": len(data),
            "sha256": sha256(data),
            **fields,
        },
        "verification": {
            "template_ramdisk_matches_payload": True,
            "header_compatible": True,
            "firmware_ramdisk_was_empty": True,
            "ramdisk_matches_payload": True,
        },
        "safety": {
            "partition_written": False,
            "boot_sent": False,
            "dtb_changed": False,
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--template-boot", required=True, type=Path)
    parser.add_argument("--uefi-boot", required=True, type=Path)
    parser.add_argument("--payload", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()

    report = compose(
        args.template_boot.resolve(),
        args.uefi_boot.resolve(),
        args.payload.resolve(),
        args.output.resolve(),
    )
    text = json.dumps(report, indent=2) + "\n"
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text, encoding="utf-8")
    print(text, end="")


if __name__ == "__main__":
    main()
