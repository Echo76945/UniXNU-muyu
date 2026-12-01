#!/usr/bin/env python3
"""Focused regression tests for verify-firmware-fd.py."""

import importlib.util
import struct
import sys
import unittest
import uuid
from pathlib import Path


MODULE_PATH = Path(__file__).with_name("verify-firmware-fd.py")
MODULE_SPEC = importlib.util.spec_from_file_location("verify_firmware_fd", MODULE_PATH)
if MODULE_SPEC is None or MODULE_SPEC.loader is None:
    raise RuntimeError("could not load verify-firmware-fd.py")
verifier = importlib.util.module_from_spec(MODULE_SPEC)
sys.modules[MODULE_SPEC.name] = verifier
MODULE_SPEC.loader.exec_module(verifier)


HEADER_LENGTH = 0x48
FILE_GUID = uuid.UUID("9b665204-a133-47a2-9396-9e2b370a4e25")
FILE_SIZE = 0x28


def write_ffs_file(data, offset):
    data[offset:offset + FILE_SIZE] = b"\0" * FILE_SIZE
    data[offset:offset + 16] = FILE_GUID.bytes_le
    data[offset + 18] = 7
    data[offset + 19] = 0
    data[offset + 20:offset + 23] = FILE_SIZE.to_bytes(3, "little")
    header = bytearray(data[offset:offset + 24])
    header[17] = header[23] = 0
    data[offset + 16] = (-sum(header)) & 0xFF


def update_fv_checksum(data):
    struct.pack_into("<H", data, 50, 0)
    words = struct.unpack_from(f"<{HEADER_LENGTH // 2}H", data, 0)
    struct.pack_into("<H", data, 50, (-sum(words)) & 0xFFFF)


def make_fv(
    *,
    name_guid=None,
    ext_header_offset=0,
    ext_header_size=0,
    file_offset=None,
    length=0x100,
):
    data = bytearray(b"\xff" * length)
    struct.pack_into("<Q", data, 32, length)
    data[40:44] = b"_FVH"
    struct.pack_into("<I", data, 44, 0)
    struct.pack_into("<H", data, 48, HEADER_LENGTH)
    struct.pack_into("<H", data, 52, ext_header_offset)
    data[54] = 0
    data[55] = 2
    data[56:HEADER_LENGTH] = b"\0" * (HEADER_LENGTH - 56)

    if name_guid is not None and ext_header_offset + 20 <= length:
        data[ext_header_offset:ext_header_offset + 16] = name_guid.bytes_le
        struct.pack_into("<I", data, ext_header_offset + 16, ext_header_size)
        default_file_offset = verifier.align(ext_header_offset + ext_header_size, 8)
    else:
        default_file_offset = HEADER_LENGTH

    target_file_offset = default_file_offset if file_offset is None else file_offset
    if target_file_offset + FILE_SIZE <= length:
        write_ffs_file(data, target_file_offset)
    update_fv_checksum(data)
    return data


class FirmwareVolumeTests(unittest.TestCase):
    def test_without_extended_header_uses_base_header_end(self):
        volume = verifier.parse_fv(make_fv(), 0, "test FV")

        self.assertIsNone(volume["name_guid"])
        self.assertEqual(volume["ext_header_offset"], 0)
        self.assertEqual(volume["file_offsets"], [HEADER_LENGTH])

    def test_file_scan_starts_after_extended_header(self):
        volume = verifier.parse_fv(
            make_fv(
                name_guid=verifier.FVMAIN_GUID,
                ext_header_offset=HEADER_LENGTH,
                ext_header_size=20,
            ),
            0,
            "test FV",
        )

        self.assertEqual(volume["name_guid"], str(verifier.FVMAIN_GUID))
        self.assertEqual(volume["ext_header_offset"], HEADER_LENGTH)
        self.assertEqual(volume["ext_header_size"], 20)
        self.assertEqual(volume["file_offsets"], [0x60])

    def test_extended_header_below_base_header_is_rejected(self):
        volume = make_fv(
            name_guid=verifier.FVMAIN_GUID,
            ext_header_offset=0x40,
            ext_header_size=20,
        )

        with self.assertRaisesRegex(ValueError, "extended header offset"):
            verifier.parse_fv(volume, 0, "test FV")

    def test_truncated_extended_header_is_rejected(self):
        volume = make_fv()
        struct.pack_into("<H", volume, 52, 0xFA)
        update_fv_checksum(volume)

        with self.assertRaisesRegex(ValueError, "extended header offset"):
            verifier.parse_fv(volume, 0, "test FV")

    def test_short_extended_header_is_rejected(self):
        volume = make_fv(
            name_guid=verifier.FVMAIN_GUID,
            ext_header_offset=HEADER_LENGTH,
            ext_header_size=16,
        )

        with self.assertRaisesRegex(ValueError, "extended header size"):
            verifier.parse_fv(volume, 0, "test FV")

    def test_extended_header_beyond_volume_is_rejected(self):
        volume = make_fv(
            name_guid=verifier.FVMAIN_GUID,
            ext_header_offset=HEADER_LENGTH,
            ext_header_size=0x1000,
        )

        with self.assertRaisesRegex(ValueError, "extended header size"):
            verifier.parse_fv(volume, 0, "test FV")

    def test_sec_entry_argument_constants(self):
        self.assertEqual(
            str(verifier.ENTRY_ARG_GUID),
            "daee82e6-8090-4e72-bfb9-78c13cd4e359",
        )
        self.assertEqual(
            verifier.ENTRY_ARG_MARKER,
            b"UNIXNUSEC: entry argument",
        )

    def test_sec_entry_argument_is_required_in_outer_fv(self):
        outer = (
            verifier.ENTRY_ARG_GUID.bytes_le
            + verifier.ENTRY_ARG_MARKER
        )

        report = verifier.verify_sec_entry_argument(outer, b"")

        self.assertEqual(report["producer_container"], "outer FVMAIN_COMPACT")
        self.assertEqual(report["guid_occurrences"], 1)
        self.assertEqual(report["producer_marker_occurrences"], 1)
        self.assertEqual(report["inner_fvmain_guid_occurrences"], 0)

    def test_sec_entry_argument_marker_missing_outside_inner_fv_is_rejected(self):
        with self.assertRaisesRegex(
            ValueError,
            "outer FVMAIN_COMPACT does not contain the SEC entry-argument producer",
        ):
            verifier.verify_sec_entry_argument(
                verifier.ENTRY_ARG_GUID.bytes_le,
                verifier.ENTRY_ARG_MARKER,
            )


if __name__ == "__main__":
    unittest.main()
