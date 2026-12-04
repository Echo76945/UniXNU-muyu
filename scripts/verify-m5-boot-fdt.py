#!/usr/bin/env python3
"""Verify the DTB appended to an M5 Android boot image."""

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import struct
import sys
import zlib


PAGE_SIZE = 4096
BOOT_HEADER_SIZE = 1584
BOOT_HEADER_VERSION = 4
FDT_MAGIC = 0xD00DFEED
FDT_BEGIN_NODE = 1
FDT_END_NODE = 2
FDT_PROP = 3
FDT_NOP = 4
FDT_END = 9


def align(value, boundary):
    return (value + boundary - 1) // boundary * boundary


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def parse_boot_kernel(data):
    if len(data) < PAGE_SIZE or data[:8] != b"ANDROID!":
        raise ValueError("boot image has no Android magic")
    kernel_size, ramdisk_size = struct.unpack_from("<II", data, 8)
    header_size = struct.unpack_from("<I", data, 20)[0]
    header_version = struct.unpack_from("<I", data, 40)[0]
    signature_size = struct.unpack_from("<I", data, 1580)[0]
    if (header_size, header_version) != (
        BOOT_HEADER_SIZE,
        BOOT_HEADER_VERSION,
    ):
        raise ValueError(
            f"unexpected boot header v{header_version}/{header_size}"
        )
    kernel_offset = align(header_size, PAGE_SIZE)
    ramdisk_offset = align(kernel_offset + kernel_size, PAGE_SIZE)
    expected_size = align(ramdisk_offset + ramdisk_size, PAGE_SIZE) + signature_size
    if len(data) != expected_size:
        raise ValueError(
            f"boot image is {len(data)} bytes, expected {expected_size}"
        )
    if kernel_offset + kernel_size > len(data):
        raise ValueError("kernel field exceeds the boot image")
    return {
        "bytes": len(data),
        "sha256": sha256(data),
        "header_size": header_size,
        "header_version": header_version,
        "kernel_offset": kernel_offset,
        "kernel_bytes": kernel_size,
        "ramdisk_bytes": ramdisk_size,
        "signature_bytes": signature_size,
    }, data[kernel_offset:kernel_offset + kernel_size]


def parse_appended_dtb(kernel):
    if kernel[:2] != b"\x1f\x8b":
        raise ValueError("kernel field does not start with a gzip stream")
    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    expanded = decompressor.decompress(kernel) + decompressor.flush()
    if not decompressor.eof:
        raise ValueError("gzip stream in the kernel field is truncated")
    if decompressor.unconsumed_tail:
        raise ValueError("gzip parser left unconsumed input")
    suffix = decompressor.unused_data
    if not suffix:
        raise ValueError("kernel field has no DTB after the gzip stream")
    return {
        "compressed_bytes": len(kernel) - len(suffix),
        "expanded_bytes": len(expanded),
        "expanded_sha256": sha256(expanded),
    }, suffix


def read_c_string(data, offset, limit, label, allow_empty):
    if offset < 0 or offset >= limit:
        raise ValueError(f"{label} offset {offset:#x} is outside its table")
    end = data.find(b"\0", offset, limit)
    if end < 0:
        raise ValueError(f"{label} at {offset:#x} is not NUL-terminated")
    if not allow_empty and end == offset:
        raise ValueError(f"{label} at {offset:#x} is empty")
    try:
        return data[offset:end].decode("utf-8"), end
    except UnicodeDecodeError as error:
        raise ValueError(f"{label} at {offset:#x} is not UTF-8") from error


def parse_fdt(data):
    if len(data) < 40:
        raise ValueError("DTB is shorter than its header")
    (
        magic,
        total_size,
        struct_offset,
        strings_offset,
        reserve_offset,
        version,
        last_compatible_version,
        boot_cpu,
        strings_size,
        struct_size,
    ) = struct.unpack_from(">10I", data)
    if magic != FDT_MAGIC:
        raise ValueError("DTB has no FDT magic")
    if total_size != len(data):
        raise ValueError(
            f"DTB header declares {total_size} bytes, got {len(data)}"
        )
    if not 16 <= version <= 17 or last_compatible_version > 17:
        raise ValueError(
            f"unsupported FDT version {version}/{last_compatible_version}"
        )
    struct_end = struct_offset + struct_size
    strings_end = strings_offset + strings_size
    if struct_offset < 40 or struct_end > total_size:
        raise ValueError("FDT structure block is outside the DTB")
    if strings_offset < 40 or strings_end > total_size:
        raise ValueError("FDT strings block is outside the DTB")
    if reserve_offset < 40 or reserve_offset + 16 > struct_offset:
        raise ValueError("FDT memory-reservation block is misplaced")

    reserve_cursor = reserve_offset
    while reserve_cursor + 16 <= struct_offset:
        address, size = struct.unpack_from(">QQ", data, reserve_cursor)
        reserve_cursor += 16
        if address == 0 and size == 0:
            break
    else:
        raise ValueError("FDT memory-reservation block has no terminator")

    nodes = {}
    stack = []
    position = struct_offset
    root_count = 0
    while position + 4 <= struct_end:
        token = struct.unpack_from(">I", data, position)[0]
        position += 4
        if token == FDT_BEGIN_NODE:
            name, terminator = read_c_string(
                data, position, struct_end, "FDT node name", allow_empty=True
            )
            if not stack:
                if name:
                    raise ValueError(f"FDT root node is named {name!r}")
                path = "/"
                root_count += 1
            else:
                if not name or "/" in name:
                    raise ValueError(f"invalid FDT child node name {name!r}")
                path = stack[-1].rstrip("/") + "/" + name
            if path in nodes:
                raise ValueError(f"duplicate FDT node {path}")
            nodes[path] = {}
            stack.append(path)
            position = align(terminator + 1, 4)
            if position > struct_end:
                raise ValueError("FDT node name padding exceeds the structure")
        elif token == FDT_END_NODE:
            if not stack:
                raise ValueError("FDT has an unmatched end-node token")
            stack.pop()
        elif token == FDT_PROP:
            if not stack or position + 8 > struct_end:
                raise ValueError("FDT property is outside a node")
            value_size, name_offset = struct.unpack_from(">II", data, position)
            position += 8
            if name_offset >= strings_size:
                raise ValueError("FDT property name offset is outside the strings")
            name, _ = read_c_string(
                data,
                strings_offset + name_offset,
                strings_end,
                "FDT property name",
                allow_empty=False,
            )
            value_end = position + value_size
            if value_end > struct_end:
                raise ValueError(f"FDT property {name!r} exceeds the structure")
            if name in nodes[stack[-1]]:
                raise ValueError(f"duplicate FDT property {stack[-1]}/{name}")
            nodes[stack[-1]][name] = data[position:value_end]
            position = align(value_end, 4)
            if position > struct_end:
                raise ValueError("FDT property padding exceeds the structure")
        elif token == FDT_NOP:
            continue
        elif token == FDT_END:
            if stack:
                raise ValueError("FDT ended before all nodes were closed")
            if position != struct_end:
                raise ValueError("FDT structure has bytes after its end token")
            break
        else:
            raise ValueError(f"unknown FDT token {token:#x} at {position - 4:#x}")
    else:
        raise ValueError("FDT structure has no end token")

    if root_count != 1:
        raise ValueError(f"FDT has {root_count} root nodes, expected one")
    return nodes, {
        "bytes": len(data),
        "sha256": sha256(data),
        "version": version,
        "last_compatible_version": last_compatible_version,
        "boot_cpuid_phys": boot_cpu,
        "nodes": len(nodes),
    }


def property_cell(node, name, path):
    values = [value for key, value in node.items() if key == name]
    if len(values) != 1:
        raise ValueError(f"{path} has {len(values)} {name!r} properties")
    value = values[0]
    if len(value) not in (4, 8):
        raise ValueError(
            f"{path}/{name} is {len(value)} bytes, expected one 32/64-bit cell"
        )
    return int.from_bytes(value, "big")


def parse_kernel_suffix(suffix, expected_tail_probe=None):
    if len(suffix) < 40 or suffix[:4] != b"\xd0\x0d\xfe\xed":
        raise ValueError("kernel suffix does not start with an FDT")
    fdt_bytes = struct.unpack_from(">I", suffix, 4)[0]
    if fdt_bytes < 40 or fdt_bytes > len(suffix):
        raise ValueError("FDT total size exceeds the appended kernel suffix")
    dtb = suffix[:fdt_bytes]
    kernel_tail = suffix[fdt_bytes:]
    if expected_tail_probe is None:
        if kernel_tail:
            raise ValueError("unexpected bytes after the appended FDT")
        return dtb, kernel_tail

    record = b"M5TAIL01" + struct.pack("<II", 32, 1) + b"M5HEAD01" + b"M5END001"
    if len(kernel_tail) != len(record):
        raise ValueError("kernel-tail probe has an unexpected total length")
    if kernel_tail != record:
        raise ValueError("kernel-tail probe sentinels or geometry differ")
    nodes, _ = parse_fdt(dtb)
    chosen = nodes.get("/chosen")
    if chosen is None or chosen.get("muyu,kernel-tail-probe") != expected_tail_probe.encode("ascii") + b"\0":
        raise ValueError("/chosen kernel-tail probe property differs")
    return dtb, kernel_tail


def verify(path, expected_start, expected_end, expected_tail_probe=None):
    boot, kernel = parse_boot_kernel(path.read_bytes())
    gzip_report, suffix = parse_appended_dtb(kernel)
    dtb, kernel_tail = parse_kernel_suffix(suffix, expected_tail_probe)
    nodes, dtb_report = parse_fdt(dtb)
    chosen = nodes.get("/chosen")
    if chosen is None:
        raise ValueError("DTB has no /chosen node")
    start = property_cell(chosen, "linux,initrd-start", "/chosen")
    end = property_cell(chosen, "linux,initrd-end", "/chosen")
    if start != expected_start:
        raise ValueError(
            f"/chosen linux,initrd-start is {start:#x}, expected {expected_start:#x}"
        )
    if end != expected_end:
        raise ValueError(
            f"/chosen linux,initrd-end is {end:#x}, expected {expected_end:#x}"
        )
    if expected_tail_probe is not None:
        chosen_probe = chosen.get("muyu,kernel-tail-probe")
        if chosen_probe != expected_tail_probe.encode("ascii") + b"\0":
            raise ValueError("/chosen kernel-tail probe property differs")
    model = None
    if "model" in nodes["/"]:
        model = nodes["/"]["model"].split(b"\0", 1)[0].decode("utf-8", "replace")
    return {
        "schema": 1,
        "status": "pass",
        "boot": {"path": str(path.resolve()), **boot},
        "kernel": {
            "bytes": len(kernel),
            "sha256": sha256(kernel),
            **gzip_report,
        },
        "dtb": {
            **dtb_report,
            "root": "/",
            "model": model,
            "initrd_start": f"{start:#x}",
            "initrd_end": f"{end:#x}",
            "initrd_bytes": end - start,
        },
        "kernel_tail": {
            "bytes": len(kernel_tail),
            "sha256": sha256(kernel_tail),
            "probe_id": expected_tail_probe,
        },
        "expected": {
            "initrd_start": f"{expected_start:#x}",
            "initrd_end": f"{expected_end:#x}",
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boot", required=True, type=Path)
    parser.add_argument(
        "--initrd-start", type=lambda value: int(value, 0), default=0x1000000
    )
    parser.add_argument(
        "--initrd-end", type=lambda value: int(value, 0), default=0x6E00000
    )
    parser.add_argument("--json", type=Path)
    parser.add_argument("--tail-probe-id")
    args = parser.parse_args()
    try:
        report = verify(args.boot, args.initrd_start, args.initrd_end, args.tail_probe_id)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    text = json.dumps(report, indent=2) + "\n"
    if args.json is not None:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
