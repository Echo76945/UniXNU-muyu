#!/usr/bin/env python3
"""Focused tests for compose-m5-uefi-payload.py."""

import importlib.util
from pathlib import Path
import struct
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).with_name("compose-m5-uefi-payload.py")
SPEC = importlib.util.spec_from_file_location("compose_m5_uefi_payload", SCRIPT)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("could not load compose-m5-uefi-payload.py")
COMPOSE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = COMPOSE
SPEC.loader.exec_module(COMPOSE)


def boot_image(kernel, ramdisk, signature_size=64):
    header = bytearray(COMPOSE.HEADER_SIZE)
    header[:8] = b"ANDROID!"
    struct.pack_into("<I", header, 8, len(kernel))
    struct.pack_into("<I", header, 12, len(ramdisk))
    struct.pack_into("<I", header, 20, COMPOSE.HEADER_SIZE)
    struct.pack_into("<I", header, 40, COMPOSE.HEADER_VERSION)
    struct.pack_into("<I", header, 1580, signature_size)
    data = bytearray(header)
    data.extend(bytes(COMPOSE.PAGE_SIZE - len(data)))
    data.extend(kernel)
    data.extend(bytes(COMPOSE.align(len(data), COMPOSE.PAGE_SIZE) - len(data)))
    data.extend(ramdisk)
    data.extend(bytes(COMPOSE.align(len(data), COMPOSE.PAGE_SIZE) - len(data)))
    data.extend(bytes(signature_size))
    return bytes(data)


class ComposeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="m5-compose-")
        self.root = Path(self.temporary.name)
        self.payload = b"payload" * 8
        self.template = self.root / "template.img"
        self.template.write_bytes(boot_image(b"old-kernel", self.payload))
        self.firmware = self.root / "firmware.img"
        self.firmware.write_bytes(boot_image(b"new-kernel", b""))
        self.payload_path = self.root / "payload.img"
        self.payload_path.write_bytes(self.payload)

    def tearDown(self):
        self.temporary.cleanup()

    def test_composes_firmware_kernel_and_template_ramdisk(self):
        output = self.root / "output.img"
        report = COMPOSE.compose(
            self.template, self.firmware, self.payload_path, output
        )

        data = output.read_bytes()
        fields = COMPOSE.boot_fields(data, "output")
        self.assertEqual(
            data[fields["kernel_offset"]:fields["kernel_offset"] + 10],
            b"new-kernel",
        )
        self.assertEqual(
            data[fields["ramdisk_offset"]:fields["ramdisk_offset"] + len(self.payload)],
            self.payload,
        )
        self.assertEqual(report["output"]["sha256"], COMPOSE.sha256(data))

    def test_rejects_firmware_with_existing_ramdisk(self):
        self.firmware.write_bytes(boot_image(b"new-kernel", b"unexpected"))

        with self.assertRaisesRegex(SystemExit, "already contains a ramdisk"):
            COMPOSE.compose(
                self.template,
                self.firmware,
                self.payload_path,
                self.root / "output.img",
            )

    def test_rejects_payload_that_differs_from_template(self):
        self.payload_path.write_bytes(self.payload + b"x")

        with self.assertRaisesRegex(SystemExit, "payload size differs"):
            COMPOSE.compose(
                self.template,
                self.firmware,
                self.payload_path,
                self.root / "output.img",
            )

    def test_rejects_header_drift(self):
        header = bytearray(self.firmware.read_bytes())
        header[100] = 1
        self.firmware.write_bytes(header)

        with self.assertRaisesRegex(SystemExit, "headers differ"):
            COMPOSE.compose(
                self.template,
                self.firmware,
                self.payload_path,
                self.root / "output.img",
            )


if __name__ == "__main__":
    unittest.main()
