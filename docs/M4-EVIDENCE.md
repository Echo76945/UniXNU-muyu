# M4 device evidence

**Verdict:** PASS, limited to visual confirmation that Mu-Silicium UEFI firmware
started on the device.

The user supplied a photograph of the tablet screen showing the Project
Silicium `Si` logo. The original camera file records 2026-11-30 22:09:34 local
time, eight seconds after the second authorized `fastboot boot` command finished
at 22:09:26. This correlates the observed screen with the verified boot image
and host boot log.

## Evidence

- Device: fastboot serial `8c0eb373`, product `muyu`, slot `a`, unlocked.
- Boot image: `mu-muyu-uefi-boot.img`, 3,043,328 bytes, SHA-256
  `8dcd6e89b2c0d2bb0ff91606f523a77a58e85fa2e80a34017c6d6ebfc0782887`.
- Boot command result: `Sending ... OKAY`, `Booting ... OKAY`, exit code `0`.
- Photo content: periodic-table `Si` symbol and text `Project Silicium`.
- Original photo: 4,096 x 3,072, 1,546,663 bytes, SHA-256
  `0b2e25b6cf2a5e4500f6c7585440b473f7f1c47e411800c58b343b27df26e754`.
- Sanitized repo copy:
  `docs/evidence/m4-uefi-project-silicium-20261130-220934-sanitized.jpg`,
  1,600 x 1,200, 102,131 bytes, SHA-256
  `601cd1e4de0f9ecf1a567a3b6dbcdd83fe38240f7fcb20cf4bf2d7e5c72b78a7`.

The original photo is preserved outside the repository at
`D:\muyu\logs\m4-uefi-project-silicium-20261130-220934.jpg`. The repository
copy is downscaled and has camera EXIF/GPS metadata removed. The original
camera EXIF records a Xiaomi Redmi K70 Ultra and timestamp
`2026:11:30 22:09:34`; GPS values were not extracted, recorded in this report,
or copied into the repository.

Machine-readable details are in `docs/evidence/M4-UEFI-EVIDENCE.json`.

## Limit

This evidence confirms that the boot image handed control to the Mu-Silicium
UEFI firmware and displayed its startup screen. It does not prove UEFI menu
interaction, UniXNU payload launch, or a later milestone.
