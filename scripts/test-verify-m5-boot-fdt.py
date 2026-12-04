#!/usr/bin/env python3
"""Focused regression tests for verify-m5-boot-fdt.py."""

import gzip
import importlib.util
from pathlib import Path
import struct
import sys
import unittest


MODULE_PATH = Path(__file__).with_name("verify-m5-boot-fdt.py")
MODULE_SPEC = importlib.util.spec_from_file_location(
    "verify_m5_boot_fdt", MODULE_PATH
)
if MODULE_SPEC is None or MODULE_SPEC.loader is None:
    raise RuntimeError("could not load verify-m5-boot-fdt.py")
verifier = importlib.util.module_from_spec(MODULE_SPEC)
sys.modules[MODULE_SPEC.name] = verifier
MODULE_SPEC.loader.exec_module(verifier)


def align(value):
    return (value + 3) & ~3


def make_fdt(start=0x1000000, end=0x6E00000, tail_probe=None):
    strings = (
        b"model\0"
        b"linux,initrd-start\0"
        b"linux,initrd-end\0"
    )
    if tail_probe is not None:
        strings += b"muyu,kernel-tail-probe\0"
    start_name = strings.index(b"linux,initrd-start")
    end_name = strings.index(b"linux,initrd-end")
    tail_name = strings.index(b"muyu,kernel-tail-probe") if tail_probe is not None else 0

    def begin_node(name):
        raw = struct.pack(">I", verifier.FDT_BEGIN_NODE) + name + b"\0"
        return raw + bytes(align(len(raw)) - len(raw))

    def end_node():
        return struct.pack(">I", verifier.FDT_END_NODE)

    def prop(name_offset, value):
        raw = struct.pack(">III", verifier.FDT_PROP, len(value), name_offset)
        raw += value
        return raw + bytes(align(len(raw)) - len(raw))

    structure = (
        begin_node(b"")
        + prop(0, b"Muyu test\0")
        + begin_node(b"chosen")
        + prop(start_name, struct.pack(">I", start))
        + prop(end_name, struct.pack(">I", end))
        + (prop(tail_name, tail_probe.encode("ascii") + b"\0") if tail_probe is not None else b"")
        + end_node()
        + end_node()
        + struct.pack(">I", verifier.FDT_END)
    )
    reserve_offset = 40
    struct_offset = reserve_offset + 16
    strings_offset = align(struct_offset + len(structure))
    total_size = strings_offset + len(strings)
    header = struct.pack(
        ">10I",
        verifier.FDT_MAGIC,
        total_size,
        struct_offset,
        strings_offset,
        reserve_offset,
        17,
        16,
        0,
        len(strings),
        len(structure),
    )
    return (
        header
        + bytes(16)
        + structure
        + bytes(strings_offset - struct_offset - len(structure))
        + strings
    )


class BootFdtTests(unittest.TestCase):
    def test_chosen_initrd_range(self):
        nodes, report = verifier.parse_fdt(make_fdt())

        self.assertEqual(
            verifier.property_cell(
                nodes["/chosen"], "linux,initrd-start", "/chosen"
            ),
            0x1000000,
        )
        self.assertEqual(
            verifier.property_cell(
                nodes["/chosen"], "linux,initrd-end", "/chosen"
            ),
            0x6E00000,
        )
        self.assertEqual(report["nodes"], 2)
        self.assertEqual(nodes["/"]["model"], b"Muyu test\0")

    def test_gzip_unused_data_is_the_dtb(self):
        dtb = make_fdt()
        stream = gzip.compress(b"expanded firmware")
        report, extracted = verifier.parse_appended_dtb(stream + dtb)

        self.assertEqual(extracted, dtb)
        self.assertEqual(report["compressed_bytes"], len(stream))
        self.assertEqual(report["expanded_bytes"], len(b"expanded firmware"))

    def test_fdt_suffix_preserves_exact_fdt_and_finds_tail_probe(self):
        probe_id = "M5TAIL-PROBE-20261204"
        dtb = make_fdt(tail_probe=probe_id)
        record = b"M5TAIL01" + struct.pack("<II", 32, 1) + b"M5HEAD01" + b"M5END001"
        suffix = dtb + record

        parsed_dtb, parsed_tail = verifier.parse_kernel_suffix(suffix, probe_id)

        self.assertEqual(parsed_dtb, dtb)
        self.assertEqual(parsed_tail, suffix[len(dtb):])

    def test_kernel_tail_probe_rejects_bad_id_padding_and_sentinels(self):
        probe_id = "M5TAIL-PROBE-20261204"
        dtb = make_fdt(tail_probe=probe_id)
        record = b"M5TAIL01" + struct.pack("<II", 32, 1) + b"M5HEAD01" + b"M5END001"
        suffix = dtb + record

        bad_record = bytearray(suffix)
        bad_record[-1] ^= 1
        for bad in (bytes(bad_record), suffix[:-1]):
            with self.subTest(bad=bad[-8:]), self.assertRaises(ValueError):
                verifier.parse_kernel_suffix(bad, probe_id)
        with self.assertRaisesRegex(ValueError, "property differs"):
            verifier.parse_kernel_suffix(suffix, "OTHER-ID")

    def test_truncated_dtb_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "declares"):
            verifier.parse_fdt(make_fdt()[:-1])

    def test_non_empty_root_name_is_rejected(self):
        dtb = bytearray(make_fdt())
        struct_offset = struct.unpack_from(">I", dtb, 8)[0]
        dtb[struct_offset + 4:struct_offset + 5] = b"x"
        with self.assertRaisesRegex(ValueError, "root node is named"):
            verifier.parse_fdt(bytes(dtb))


if __name__ == "__main__":
    unittest.main()
