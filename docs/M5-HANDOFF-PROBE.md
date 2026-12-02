# M5 pre-DarwinBoot handoff probe

**Status:** hosted build, artifact verification, offline RAM-only packaging,
byte-for-byte reproducibility and one authorized device test complete. The
device did not paint any handoff block, so UniXNU application entry was not
proven. A BDS direct-start probe is now prepared. M5 remains pending until the
physical device proves that XNU executed.

## Why this probe exists

The authorized `46589491990` stage-probe boot displayed the UEFI driver list,
QSEE/SMC errors and the Project Silicium logo, then reset to HyperOS. It showed
neither DarwinBoot's four dark-gray bottom blocks nor its top `DarwinEnter` bar.
That places the failure before DarwinBoot's post-GOP probe, but does not show
which earlier handoff step failed.

## Top-edge signals

UniXNU now paints four cumulative blocks along the top edge. Reached blocks are
green; untouched blocks are dark gray. Every marker repaints the complete row,
so the visible state describes the last known stage even if the boot manager
redraws its screen. Stage 1 now holds for five seconds before UniXNU continues;
later stages hold for 250 ms.

| Top-edge observation | Last proven stage |
| --- | --- |
| No top blocks | `UniXNU.efi` application entry did not run |
| 1 green, held for 5 seconds | `UniXNUApplicationEntry()` ran |
| 2 green | Default selection returned and `UniXNUBootEntry()` was called |
| 3 green | `gUniXNULoaderProtocolGuid` was found and returned a loader |
| 4 green | Kext staging completed; `Loader->Boot()` is the next call |

The fourth block is painted immediately before the call, with no intervening
operation except the call itself.

## Combined decision table

| Top blocks | Bottom blocks | Interpretation |
| --- | --- | --- |
| none | none | BDS did not start the UniXNU application, or it crashed before entry |
| 1 | none | Application entry ran; failure is in configuration, driver injection, UI/menu or default selection |
| 2 | none | Boot entry began; loader protocol was not found, or device-tree/initrd preparation failed before `RunXnu()` |
| 3 | none | Loader protocol exists; revision validation or kext staging failed before `Loader->Boot()` |
| 4 | none | `Loader->Boot()` was called, but DarwinBoot did not reach GOP video acquisition in `Boot()` |
| 4 | 4 dark gray | DarwinBoot acquired GOP video; kernel read or parse failed |
| 4 | 1-4 green | DarwinBoot progressed through the corresponding bottom-edge stages |
| 4 | 4 green + top bar | `DarwinEnter` was reached immediately before the XNU branch |

## Implementation

- UniXNU pin:
  `5fb27f3eece0512210eecfea18c551600db8e5b3`
- Patch: `patches/uefi/muyu-unixnu-handoff-probe.patch`
- Current patch SHA-256:
  `f8b1c5262d18527810606a210591502f52d7506f900473b919914347908e3c47`
- Static verifier: `scripts/verify-unixnu-handoff-probe.py`
- Hosted workflow: `.github/workflows/build-muyu-firmware.yml`

The patch adds `UniXNUHandoffProbe()`, calls it from the application entry, from
`UniXNUBootEntry()`, after loader-protocol lookup, and immediately before
`Loader->Boot()`. The workflow applies and verifies the patch, includes the new
source in `unixnu.diff`, and uploads
`unixnu-handoff-probe-verification.json` with the firmware artifact.

## Hosted build

Run `46594841884` succeeded:

- URL: <https://github.com/Echo76945/UniXNU-muyu/actions/runs/46594841884>
- Head SHA: `cb4bb3f95bba6a2585b6c2d8c8763d63527ebbb1`
- Artifact: `muyu-uefi-fd-46594841884-1`
- Artifact ID: `15461172308`
- Artifact bytes: `4492481`
- Artifact SHA-256:
  `573defd2a775df97bd0f67e741daea0270003b603aed69eb6a6cf07a4201c46a`

All `27/27` entries in `SHA256SUMS.txt` pass locally. The workflow and local
verification reports both agree on:

- UEFI FD SHA-256:
  `854d83fc954de776bea9b399fd53aa3f3a7e92623f86378ecb1d4efa44c4b95f`
- UEFI boot image SHA-256:
  `db8d4d075d4a8c3121fe86a3793baf8e8bc2b0b999ace07d8c43eb6edf7bf22e`
- UniXNU kernel field bytes: `3032300`
- UniXNU kernel field SHA-256:
  `58e3ae7dcf099fb925d52403c0638c969f24ad67a960659be1ef6599085dd246`
- UniXNU handoff verifier: PASS, four ordered checkpoints
- DarwinBoot bottom-stage verifier: PASS, four ordered checkpoints
- all six required firmware modules present

## RAM-only candidate

The verified UEFI boot image was composed with the previously verified payload
and the six-second XNU entry-reset probe:

`D:\muyu\artifacts\m5-handoff-probe-run-46594841884\entry-reset-6\muyu-m5-entry-reset.img`

- Bytes: `101609472`
- SHA-256:
  `5f83c7e9b41b867fa0826b3153a3d8ff3b536618d256258b690248fc915fd8bf`
- Payload SHA-256:
  `5fe7006a10d40c55fdabaf2480996fcb97ac91c1ce00ec55c01bb699bf227816`
- Embedded kernel SHA-256:
  `13ee82f5f41835cfff8ffcd481926abbcead95448e85b55f0a74114ba3b66fb5`
- POST HMAC metadata SHA-256:
  `6586b965a713ee64d9e9434fb99d48c74c465f720c4dd84cfaf5442150b27a80`
- Entry VA: `0xfffffff00aeed488`
- Entry cave VA: `0xfffffff00aeed500`
- Reset delay: `6` seconds

The entry-probe and ADT verifiers pass. The ADT remains 20 nodes with the
RAMDisk, trustcache and root-policy placeholders zeroed. A separate packaging
pass produced a byte-identical base, payload and final boot image.

Exact provenance is in `docs/evidence/M5-HANDOFF-PROBE.json`.

## Device test

After explicit authorization, the handoff image was booted RAM-only at
`2026-12-01T15:19:09+08:00`:

```text
fastboot boot D:\muyu\artifacts\m5-handoff-probe-run-46594841884\entry-reset-6\muyu-m5-entry-reset.img
```

Fastboot reported `Sending OKAY`, `Booting OKAY`, exit `0`, and finished in
`2.715` seconds; the complete host command span was `4.872` seconds. ADB
returned at `2026-12-01T15:20:05+08:00`; Android reported
`sys.boot_completed=1`, `ro.boot.bootreason=bootloader`, and boot ID
`b1eb36ce-1325-49e4-bc1b-c7938caf5372`.

The display again showed the UEFI driver-loading text, QSEE/SMC compatibility
errors and the Project Silicium logo, followed by a brief flicker and reset to
HyperOS. No top-edge handoff block appeared, including the stage-1 block at the
first executable statement of `UniXNUApplicationEntry()`. No bottom block or
`DarwinEnter` bar appeared.

The driver-loading text includes `UniXNUDxe.efi`, proving that the image was
mapped but not that its entry point completed before BDS selected Android.
The next diagnostic is
`patches/uefi/muyu-bds-direct-unixnu-start.patch`; its decision table is in
`docs/M5-BDS-DIRECT-START.md`.

This authorization has been consumed. No additional device boot is permitted
without a new explicit authorization.

## Payload-SFS diagnostic continuation (2026-12-02)

The latest device photo still shows the built-in configuration fallback and
`payload SFS handle missing`. Its bottom-edge payload stages are not clearly
visible, so this photo does not establish a stage count. The previously tested
firmware artifact `46817260649` contains an older `unixnu.diff` and does not
contain the latest runtime I/O and connection diagnostics.

The corrected patch now preserves the compact probe status in the no-payload
configuration fallback, adds the DiskIo INF dependency, allocates the read-only
512-byte DiskIo probe buffer according to `IoAlign`, and removes the unsafe
unaligned BlockIo read fallback. Static verification, Python compilation,
patch reverse-application, JSON validation and diff whitespace checks pass.
The UEFI C code has not yet been compiled and no firmware artifact containing
this exact patch has been built. M5 remains pending; no device operation was
performed for this continuation. Any later device test requires a fresh
single-use authorization for the exact RAM-only candidate.

## Safety

Building and inspecting this image is offline work. Running it requires a new,
explicit single-use authorization for `fastboot boot`. Never use
`fastboot flash`, erase, restore, format or relock for this diagnostic.
