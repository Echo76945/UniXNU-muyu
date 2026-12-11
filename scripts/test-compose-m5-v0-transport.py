#!/usr/bin/env python3
"""Focused tests for compose-m5-v0-transport.py."""

import importlib.util
from pathlib import Path
import struct
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).with_name("compose-m5-v0-transport.py")
SPEC = importlib.util.spec_from_file_location("compose_m5_v0_transport", SCRIPT)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("could not load compose-m5-v0-transport.py")
COMPOSE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = COMPOSE
SPEC.loader.exec_module(COMPOSE)


def fat_payload(size=4096):
    payload = bytearray(size)
    payload[0:3] = b"\xeb\x3c\x90"
    struct.pack_into("<H", payload, 11, 512)
    struct.pack_into("<H", payload, 19, size // 512)
    payload[510:512] = b"\x55\xaa"
    return bytes(payload)


def boot_v4(kernel, ramdisk):
    header = bytearray(COMPOSE.V4_HEADER_SIZE)
    header[:8] = COMPOSE.BOOT_MAGIC
    struct.pack_into("<I", header, 8, len(kernel))
    struct.pack_into("<I", header, 12, len(ramdisk))
    struct.pack_into("<I", header, 20, COMPOSE.V4_HEADER_SIZE)
    struct.pack_into("<I", header, 40, 4)
    struct.pack_into("<I", header, 1580, COMPOSE.V4_SIGNATURE_SIZE)
    data = bytearray(header)
    data.extend(bytes(COMPOSE.PAGE_SIZE - len(data)))
    data.extend(kernel)
    data.extend(bytes(COMPOSE.align(len(data)) - len(data)))
    data.extend(ramdisk)
    data.extend(bytes(COMPOSE.align(len(data)) - len(data)))
    data.extend(bytes(COMPOSE.V4_SIGNATURE_SIZE))
    return bytes(data)


class ComposeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="m5-v0-")
        self.root = Path(self.temporary.name)
        self.kernel = b"verified kernel field"
        self.payload = fat_payload()
        self.saved_constants = (
            COMPOSE.EXPECTED_KERNEL_BYTES,
            COMPOSE.EXPECTED_KERNEL_SHA256,
            COMPOSE.EXPECTED_PAYLOAD_BYTES,
            COMPOSE.EXPECTED_PAYLOAD_SHA256,
        )
        COMPOSE.EXPECTED_KERNEL_BYTES = len(self.kernel)
        COMPOSE.EXPECTED_KERNEL_SHA256 = COMPOSE.sha256(self.kernel)
        COMPOSE.EXPECTED_PAYLOAD_BYTES = len(self.payload)
        COMPOSE.EXPECTED_PAYLOAD_SHA256 = COMPOSE.sha256(self.payload)
        self.source = self.root / "v4.img"
        self.source.write_bytes(boot_v4(self.kernel, self.payload))
        self.payload_path = self.root / "payload.img"
        self.payload_path.write_bytes(self.payload)
        self.report_path = self.root / "report.json"

    def tearDown(self):
        (
            COMPOSE.EXPECTED_KERNEL_BYTES,
            COMPOSE.EXPECTED_KERNEL_SHA256,
            COMPOSE.EXPECTED_PAYLOAD_BYTES,
            COMPOSE.EXPECTED_PAYLOAD_SHA256,
        ) = self.saved_constants
        self.temporary.cleanup()

    def test_converts_geometry_without_changing_kernel_or_payload(self):
        output = self.root / "v0.img"
        report = COMPOSE.compose(
            self.source, self.payload_path, output, self.report_path
        )

        data = output.read_bytes()
        self.assertEqual(data[:8], COMPOSE.BOOT_MAGIC)
        self.assertEqual(struct.unpack_from("<I", data, 8)[0], len(self.kernel))
        self.assertEqual(struct.unpack_from("<I", data, 12)[0], COMPOSE.KERNEL_ADDRESS)
        self.assertEqual(struct.unpack_from("<I", data, 16)[0], len(self.payload))
        self.assertEqual(struct.unpack_from("<I", data, 20)[0], COMPOSE.RAMDISK_ADDRESS)
        self.assertEqual(struct.unpack_from("<I", data, 32)[0], COMPOSE.TAGS_ADDRESS)
        self.assertEqual(struct.unpack_from("<I", data, 36)[0], COMPOSE.PAGE_SIZE)
        self.assertEqual(struct.unpack_from("<I", data, 40)[0], 0)
        self.assertEqual(data[COMPOSE.PAGE_SIZE:COMPOSE.PAGE_SIZE + len(self.kernel)], self.kernel)
        ramdisk_offset = COMPOSE.align(COMPOSE.PAGE_SIZE + len(self.kernel))
        self.assertEqual(data[ramdisk_offset:ramdisk_offset + len(self.payload)], self.payload)
        self.assertEqual(len(data), report["output"]["bytes"])
        self.assertFalse(report["safety"]["hardware_tested"])

    def test_rejects_payload_changed_outside_source_ramdisk(self):
        changed = fat_payload()
        changed = changed[:-2] + b"\xaa\x55"
        self.payload_path.write_bytes(changed)

        with self.assertRaisesRegex(ValueError, "not byte-identical"):
            COMPOSE.compose(
                self.source,
                self.payload_path,
                self.root / "v0.img",
                self.report_path,
            )

    def test_rejects_invalid_fat_geometry(self):
        changed = bytearray(fat_payload())
        changed[511] = 0
        self.payload = bytes(changed)
        self.source.write_bytes(boot_v4(self.kernel, self.payload))
        self.payload_path.write_bytes(self.payload)
        COMPOSE.EXPECTED_PAYLOAD_SHA256 = COMPOSE.sha256(self.payload)

        with self.assertRaisesRegex(ValueError, "FAT boot-sector signature"):
            COMPOSE.compose(
                self.source,
                self.payload_path,
                self.root / "v0.img",
                self.report_path,
            )

    def test_rejects_expected_hash_mismatch(self):
        COMPOSE.EXPECTED_KERNEL_SHA256 = "0" * 64
        with self.assertRaisesRegex(ValueError, "kernel field differs"):
            COMPOSE.compose(
                self.source,
                self.payload_path,
                self.root / "v0.img",
                self.report_path,
            )

    def test_rejects_v0_source(self):
        source = bytearray(self.source.read_bytes())
        struct.pack_into("<I", source, 40, 0)
        self.source.write_bytes(source)

        with self.assertRaisesRegex(ValueError, "expected Android v4"):
            COMPOSE.compose(
                self.source,
                self.payload_path,
                self.root / "v0.img",
                self.report_path,
            )


if __name__ == "__main__":
    unittest.main()
