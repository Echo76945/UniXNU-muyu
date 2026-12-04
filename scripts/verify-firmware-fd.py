#!/usr/bin/env python3
"""Verify the muyu Mu-Silicium FD and its compressed FVMAIN integration."""

import argparse
import hashlib
import json
import lzma
import struct
import uuid
from pathlib import Path

FD_BASE = 0xA7100000
FD_SIZE = 0x300000
MAX_FV = 64 << 20
LZMA_GUID = uuid.UUID("ee4e5898-3914-4259-9d6e-dc7bd79403cf")
FVMAIN_GUID = uuid.UUID("cd8d4c84-20ad-4073-8a28-3400fae05941")
ENTRY_ARG_GUID = uuid.UUID("daee82e6-8090-4e72-bfb9-78c13cd4e359")
DIAGNOSTIC_CONFIG_GUID = uuid.UUID("4d5a8b22-4421-4d8a-9476-ad4e97df27f1")
REQUIRED_MODULES = {
    "UniXNU": uuid.UUID("9b665204-a133-47a2-9396-9e2b370a4e25"),
    "UniXNUDxe": uuid.UUID("29b950cf-586d-49ea-9d71-f88645ccdaf6"),
    "UniXNURamDiskDxe": uuid.UUID("75ca63ad-fbae-4a06-92a0-f937c671251d"),
    "DarwinBoot": uuid.UUID("1b64af87-8415-4b57-9b16-680d70913b9f"),
    "OneCryptoBinDxe": uuid.UUID("a7d8a8e6-2b1c-4d5f-9e3a-1c8f6b2d4e5a"),
    "OneCryptoLoaderDxe": uuid.UUID("4f25834d-11d0-4a8f-9860-72b303b9f242"),
}


def fail(message):
    raise ValueError(message)


def align(value, boundary):
    return (value + boundary - 1) & -boundary


def size24(data, offset):
    if offset < 0 or offset + 3 > len(data):
        fail("truncated UEFI section or file size")
    return int.from_bytes(data[offset:offset + 3], "little")


def sections(data, start, end):
    while start < end:
        length = size24(data, start)
        if length < 4 or start + length > end:
            fail("invalid UEFI section boundary")
        yield start, data[start + 3], data[start:start + length]
        start = align(start + length, 4)
    if start != align(end, 4):
        fail("invalid UEFI section alignment")


def parse_fv(data, offset, label):
    if offset + 72 > len(data):
        fail(f"{label}: truncated firmware volume header")
    if data[offset + 40:offset + 44] != b"_FVH":
        fail(f"{label}: _FVH signature missing at 0x{offset + 40:x}")
    length = struct.unpack_from("<Q", data, offset + 32)[0]
    header_length = struct.unpack_from("<H", data, offset + 48)[0]
    if length > MAX_FV or length <= 0:
        fail(f"{label}: invalid firmware volume length {length:#x}")
    if header_length < 72 or header_length & 1 or header_length > length:
        fail(f"{label}: invalid firmware header length {header_length:#x}")
    if offset + length > len(data):
        fail(f"{label}: firmware volume extends beyond its container")
    words = struct.unpack_from(f"<{header_length // 2}H", data, offset)
    if sum(words) & 0xFFFF:
        fail(f"{label}: firmware volume header checksum mismatch")

    ext_header_offset = struct.unpack_from("<H", data, offset + 52)[0]
    ext_header_size = 0
    name_guid = None
    if ext_header_offset:
        if ext_header_offset < header_length or ext_header_offset + 20 > length:
            fail(f"{label}: invalid firmware volume extended header offset")
        ext_header_at = offset + ext_header_offset
        ext_header_size = struct.unpack_from("<I", data, ext_header_at + 16)[0]
        if ext_header_size < 20 or ext_header_size > length - ext_header_offset:
            fail(f"{label}: invalid firmware volume extended header size")
        name_guid = str(uuid.UUID(bytes_le=bytes(data[ext_header_at:ext_header_at + 16])))
        at = align(ext_header_at + ext_header_size, 8)
    else:
        at = align(offset + header_length, 8)

    end = offset + length
    if at > end:
        fail(f"{label}: firmware files start beyond the firmware volume")
    files = []
    while at + 24 <= end and data[at:at + 24] != b"\xff" * 24:
        file_size = size24(data, at + 20)
        if file_size < 24 or file_size == 0xFFFFFF or at + file_size > end:
            fail(f"{label}: invalid firmware file boundary at 0x{at:x}")
        file_type = data[at + 18]
        if data[at + 19] not in (0, 4):
            fail(f"{label}: unsupported firmware file alignment")
        header = bytearray(data[at:at + 24])
        header[17] = header[23] = 0
        if sum(header) & 0xFF:
            fail(f"{label}: firmware file header checksum mismatch at 0x{at:x}")
        files.append({
            "offset": at - offset,
            "guid": str(uuid.UUID(bytes_le=bytes(data[at:at + 16]))),
            "type": file_type,
            "size": file_size,
        })
        at = align(at + file_size, 8)
    if any(value != 0xFF for value in data[at:end]):
        fail(f"{label}: unexpected data after firmware files")
    return {
        "offset": offset,
        "length": length,
        "header_length": header_length,
        "ext_header_offset": ext_header_offset,
        "ext_header_size": ext_header_size,
        "name_guid": name_guid,
        "files": files,
        "file_offsets": [item["offset"] + offset for item in files],
    }


def decompress_fvmain(firmware, outer):
    matches = []
    for file_offset in outer["file_offsets"]:
        file_size = size24(firmware, file_offset + 20)
        file_blob = firmware[file_offset:file_offset + file_size]
        if len(file_blob) < 24 or file_blob[18] != 0x0B:
            continue
        for section_offset, kind, section in sections(file_blob, 24, len(file_blob)):
            if kind != 2 or len(section) < 24 or uuid.UUID(bytes_le=section[4:20]) != LZMA_GUID:
                continue
            data_offset = struct.unpack_from("<H", section, 20)[0]
            if data_offset != 24:
                fail("compressed FV section uses an unsupported header")
            try:
                decoder = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE, memlimit=MAX_FV * 2)
                expanded = decoder.decompress(section[data_offset:], max_length=MAX_FV + 1)
            except lzma.LZMAError as error:
                raise ValueError(f"invalid LZMA firmware volume: {error}") from error
            if len(expanded) > MAX_FV or not decoder.eof or decoder.unused_data:
                fail("compressed FV exceeds bounds or has trailing data")
            volumes = [
                (at, content)
                for at, section_kind, content in sections(expanded, 0, len(expanded))
                if section_kind == 0x17
            ]
            if len(volumes) != 1 or volumes[0][0] != 4:
                fail("compressed stream does not contain exactly one nested FV")
            matches.append((section_offset, expanded))
    if len(matches) != 1:
        fail(f"expected one LZMA FVMAIN section, found {len(matches)}")
    return matches[0][1]


def verify_sec_entry_argument(outer_fv, expanded_fvmain):
    guid_bytes = ENTRY_ARG_GUID.bytes_le
    outer_guid_count = outer_fv.count(guid_bytes)
    if outer_guid_count == 0:
        fail("outer FVMAIN_COMPACT does not contain the SEC entry-argument HOB GUID")
    return {
        "guid": str(ENTRY_ARG_GUID),
        "producer_container": "outer FVMAIN_COMPACT",
        "guid_occurrences": outer_guid_count,
        "inner_fvmain_guid_occurrences": expanded_fvmain.count(guid_bytes),
    }


def verify_fv_config(expanded_fvmain, expected_path):
    expected = expected_path.read_bytes()
    inner_offset = 8 if expanded_fvmain[8 + 40:8 + 44] == b"_FVH" else 0
    inner = parse_fv(expanded_fvmain, inner_offset, "FVMAIN")
    matches = [
        item
        for item in inner["files"]
        if item["guid"].lower() == str(DIAGNOSTIC_CONFIG_GUID)
    ]
    if len(matches) != 1:
        fail(f"expected one diagnostic config FFS file, found {len(matches)}")

    file_info = matches[0]
    if file_info["type"] != 0x02:
        fail("diagnostic config FFS file is not FREEFORM type")
    file_offset = inner["offset"] + file_info["offset"]
    file_blob = expanded_fvmain[file_offset:file_offset + file_info["size"]]
    raw_sections = [
        section
        for _, kind, section in sections(file_blob, 24, len(file_blob))
        if kind == 0x19
    ]
    if len(raw_sections) != 1:
        fail(f"expected one diagnostic RAW section, found {len(raw_sections)}")
    actual = raw_sections[0][4:]
    if actual != expected:
        fail("diagnostic RAW section does not exactly match the source TOML")

    return {
        "guid": str(DIAGNOSTIC_CONFIG_GUID),
        "file_type": "FREEFORM",
        "raw_section_bytes": len(actual),
        "sha256": hashlib.sha256(actual).hexdigest(),
        "matches_source": True,
    }


def verify(path, fv_config_path=None):
    data = path.read_bytes()
    if len(data) != FD_SIZE:
        fail(f"FD is {len(data):#x} bytes, expected {FD_SIZE:#x}")
    outer = parse_fv(data, 0, "outer FV")
    if outer["length"] != FD_SIZE:
        fail(f"outer FV length is {outer['length']:#x}, expected {FD_SIZE:#x}")
    expanded = decompress_fvmain(data, outer)
    inner = parse_fv(expanded, 8, "FVMAIN")
    if inner["name_guid"] is None or inner["name_guid"].lower() != str(FVMAIN_GUID):
        fail(f"FVMAIN name GUID is {inner['name_guid']}, expected {FVMAIN_GUID}")
    sec_entry_argument = verify_sec_entry_argument(
        data[:outer["length"]],
        expanded,
    )
    fv_config = verify_fv_config(expanded, fv_config_path) if fv_config_path else None

    present = {item["guid"].lower() for item in inner["files"]}
    required = {}
    missing = []
    for name, identifier in REQUIRED_MODULES.items():
        found = str(identifier).lower() in present
        required[name] = {
            "guid": str(identifier),
            "present": found,
        }
        if not found:
            missing.append(f"{name} ({identifier})")
    if missing:
        fail("FVMAIN is missing required modules: " + ", ".join(missing))

    return {
        "path": str(path.resolve()),
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "uefi_fd": {
            "base": hex(FD_BASE),
            "size": hex(FD_SIZE),
        },
        "outer_fv": outer,
        "compressed_fvmain": {
            "expanded_bytes": len(expanded),
            "name_guid": inner["name_guid"],
            "files": inner["files"],
        },
        "required_modules": required,
        "sec_entry_argument": sec_entry_argument,
        "fv_diagnostic_config": fv_config,
        "valid": True,
        "hardware_tested": False,
        "m4_status": "BLOCKED",
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("fd", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--fv-config", type=Path)
    args = parser.parse_args()

    try:
        report = verify(args.fd, args.fv_config)
    except (OSError, ValueError) as error:
        parser.exit(1, f"FAIL: {error}\n")

    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(text, end="")
    for name, item in report["required_modules"].items():
        print(f"PASS: {name} {item['guid']}")
    print(
        f"PASS: {args.fd} is {report['bytes']} bytes; "
        f"sha256={report['sha256']}; M4 remains BLOCKED pending device evidence"
    )


if __name__ == "__main__":
    main()
