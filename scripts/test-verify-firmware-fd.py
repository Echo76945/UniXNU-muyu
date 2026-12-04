#!/usr/bin/env python3
"""Focused regression tests for verify-firmware-fd.py."""

import importlib.util
import struct
import tempfile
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


def finalize_ffs_header(blob):
    header = bytearray(blob[:24])
    header[16] = header[17] = header[23] = 0
    blob[16] = (-sum(header)) & 0xFF


def make_fv_config_file(guid, payloads, *, file_type=0x02):
    sections = bytearray()
    for index, (kind, payload) in enumerate(payloads):
        sections.extend((len(payload) + 4).to_bytes(3, "little"))
        sections.append(kind)
        sections.extend(payload)
        if index + 1 < len(payloads):
            while len(sections) & 3:
                sections.append(0xFF)

    blob = bytearray(b"\xff" * 24)
    blob[:16] = guid.bytes_le
    blob[18] = file_type
    blob[19] = 0
    blob[20:23] = (24 + len(sections)).to_bytes(3, "little")
    finalize_ffs_header(blob)
    return bytes(blob) + bytes(sections)


def make_fv_with_files(files, *, length=0x400):
    fv = make_fv(length=length)
    offset = 0x48
    for file_blob in files:
        end = offset + len(file_blob)
        if end > len(fv):
            raise ValueError("test FFS files exceed fixture FV")
        fv[offset:end] = file_blob
        offset = verifier.align(end, 8)
    if offset < len(fv):
        fv[offset:] = b"\xff" * (len(fv) - offset)
    update_fv_checksum(fv)
    return fv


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
    def test_fv_config_raw_section_matches_source_and_rejects_mismatch(self):
        payload = b"version = 1\n[[entry]]\ntitle = \"FV config PASS\"\n"
        fv = make_fv_with_files([
            make_fv_config_file(verifier.DIAGNOSTIC_CONFIG_GUID, [(0x19, payload)])
        ])
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "unixnu.toml"
            config_path.write_bytes(payload)
            report = verifier.verify_fv_config(fv, config_path)
            self.assertTrue(report["matches_source"])
            self.assertEqual(report["raw_section_bytes"], len(payload))
            config_path.write_bytes(payload + b"# changed\n")
            with self.assertRaisesRegex(ValueError, "does not exactly match"):
                verifier.verify_fv_config(fv, config_path)

    def test_missing_fv_config_file_is_rejected(self):
        payload = b"config"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            path.write_bytes(payload)
            with self.assertRaisesRegex(ValueError, "expected one diagnostic config"):
                verifier.verify_fv_config(make_fv_with_files([]), path)

    def test_duplicate_fv_config_guid_is_rejected(self):
        payload = b"config"
        file_blob = make_fv_config_file(
            verifier.DIAGNOSTIC_CONFIG_GUID, [(0x19, payload)]
        )
        fv = make_fv_with_files([file_blob, file_blob])

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            path.write_bytes(payload)
            with self.assertRaisesRegex(ValueError, "found 2"):
                verifier.verify_fv_config(fv, path)

    def test_fv_config_requires_exactly_one_raw_section(self):
        payload = b"config"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            path.write_bytes(payload)
            for sections, expected_count in (([], 0), ([(0x19, payload), (0x19, payload)], 2)):
                fv = make_fv_with_files([
                    make_fv_config_file(verifier.DIAGNOSTIC_CONFIG_GUID, sections)
                ])
                with self.subTest(raw_sections=expected_count):
                    with self.assertRaisesRegex(ValueError, f"found {expected_count}"):
                        verifier.verify_fv_config(fv, path)

    def test_fv_config_must_be_freeform_and_contain_raw_section(self):
        payload = b"config"
        fv = make_fv_with_files([
            make_fv_config_file(
                verifier.DIAGNOSTIC_CONFIG_GUID, [(0x19, payload)], file_type=0x07
            )
        ])

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            path.write_bytes(payload)
            with self.assertRaisesRegex(ValueError, "not FREEFORM"):
                verifier.verify_fv_config(fv, path)

    def test_fv_config_raw_section_must_match_source_bytes(self):
        payload = b"config"
        fv = make_fv_with_files([
            make_fv_config_file(verifier.DIAGNOSTIC_CONFIG_GUID, [(0x19, b"other")])
        ])

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            path.write_bytes(payload)
            with self.assertRaisesRegex(ValueError, "does not exactly match"):
                verifier.verify_fv_config(fv, path)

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

    def test_sec_entry_argument_is_required_in_outer_fv(self):
        outer = verifier.ENTRY_ARG_GUID.bytes_le

        report = verifier.verify_sec_entry_argument(outer, b"")

        self.assertEqual(report["producer_container"], "outer FVMAIN_COMPACT")
        self.assertEqual(report["guid_occurrences"], 1)
        self.assertEqual(report["inner_fvmain_guid_occurrences"], 0)

    def test_sec_entry_argument_guid_missing_outside_inner_fv_is_rejected(self):
        with self.assertRaisesRegex(
            ValueError,
            "outer FVMAIN_COMPACT does not contain the SEC entry-argument HOB GUID",
        ):
            verifier.verify_sec_entry_argument(
                b"",
                verifier.ENTRY_ARG_GUID.bytes_le,
            )


if __name__ == "__main__":
    unittest.main()
