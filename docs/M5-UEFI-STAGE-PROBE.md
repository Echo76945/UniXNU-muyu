# M5 UEFI stage probe

**Status:** hosted firmware build and offline RAM-only packaging PASS; device
observation pending. M5 itself remains pending until the physical device proves
that XNU executed.

## Why this probe exists

The six-second and twenty-second XNU entry-reset probes reset the device with
effectively the same pre-kernel delay. Moving the XNU-side reset by fourteen
seconds did not move the Android kernel start time, so the reboot happened
before the injected XNU entry code could be shown to execute.

The next image therefore observes DarwinBoot itself. It must distinguish a
failure in DarwinBoot validation from a failure after the loader calls
`ExitBootServices`.

## Panel signals

DarwinBoot paints four equal blocks along the bottom edge. The recovered blocks
are green; blocks not reached remain dark gray.

| Observation | Last proven stage |
| --- | --- |
| No bottom blocks | DarwinBoot did not reach GOP acquisition in `Boot()` |
| Four dark-gray blocks | GOP video was acquired, but kernel read or parse failed |
| 1 green | Kernel read and Mach-O parse completed |
| 2 green | Device tree and sidecars validated |
| 3 green | XNU memory window populated and inputs copied |
| 4 green | Final memory map prepared; the next operation is `ExitBootServices` |
| 4 green plus top green bar | `ExitBootServices` returned and `DarwinEnter` executed |

The existing top green bar keeps its established meaning: control reached
`DarwinEnter` immediately before cache maintenance, MMU shutdown and the branch
to XNU. It is not treated as proof that the XNU entry instruction executed.

## Implementation

- Hosted workflow: `.github/workflows/build-muyu-firmware.yml`
- Patch: `patches/uefi/muyu-darwinboot-stage-probe.patch`
- Pinned DarwinBoot:
  `5243c68ec332a227fe3680cd5da6d5a0e127035c`
- Pinned UniXNU:
  `5fb27f3eece0512210eecfea18c551600db8e5b3`
- Static verifier: `scripts/verify-darwinboot-stage-probe.py`

The workflow initializes the exact DarwinBoot submodule, applies the patch,
verifies checkpoint order and records the resulting source diff. No device
partition is written by this path.

## Hosted build

The first build carrying the stage probe succeeded:

- Workflow run: `46589491990`
- Run URL:
  <https://github.com/Echo76945/UniXNU-muyu/actions/runs/46589491990>
- Attempt: `1`
- Conclusion: `success`
- Head SHA: `4c0f6a305ea8dd9e56f9d5fd8e7220fde6bcafae`
- Artifact name: `muyu-uefi-fd-46589491990-1`
- Artifact ID: `15458259480`
- Artifact bytes: `4488075`
- Artifact SHA-256:
  `83a7de78702e0b1cf7e7649177e0de79cf093cd203868ae760af8883704ca581`

The downloaded artifact passed all 26 entries in `SHA256SUMS.txt`. The
workflow recorded:

- UEFI FD:
  `6b879d2e5d905e74cb32eb8debcebd7a6f96aebddd90c4551f5f3eb5756daa2a`
- UEFI boot image:
  `e330c1b888790a65a2f65d1751257f4fcb7f8c438c3a67d3055ee038addd3e42`
- Patched DarwinBoot source:
  `17a2f57db8ef6714836757e367a2ccd2e7d5e23153862e3317cac3577d1acbec`
- DarwinBoot patch/diff:
  `216671127ca3fa4b64a5754ee297c80d94a791f9a211130aa5069694619d35ed`
- Stage verification: PASS, four ordered checkpoints

## Composed RAM-only image

The verified new UEFI boot image was merged with the existing verified payload
using `scripts/compose-m5-uefi-payload.py`, then the six-second XNU entry-reset
probe was applied with `scripts/prepare-m5-entry-probe.py`.

- Base composed image:
  `D:\muyu\artifacts\m5-stage-probe-run-46589491990\composed-base\muyu-m5-stage-base.img`
- Base bytes: `101609472`
- Base SHA-256:
  `653fcd0ae87d4a043d72c02b9932b44ca6d89d37c38539d80497f02411f754eb`
- New firmware kernel field bytes: `3032079`
- New firmware kernel field SHA-256:
  `5b2ec6ce001cc304c2b2ebd8ea70fa413082f32855a4da0ff342e72681dd946f`
- Input payload SHA-256:
  `cc1afd96c793b63aeb046789f473d3a7006db23fe7070519aef0e4cc41eb80af`

The final candidate is:

`D:\muyu\artifacts\m5-stage-probe-run-46589491990\entry-reset-6\muyu-m5-entry-reset.img`

- Bytes: `101609472`
- SHA-256:
  `138c8ce4de0bb674d9f14329065337533ac4ed90384a713c51dc795c4df77475`
- Patched payload SHA-256:
  `5fe7006a10d40c55fdabaf2480996fcb97ac91c1ce00ec55c01bb699bf227816`
- Embedded patched kernel SHA-256:
  `13ee82f5f41835cfff8ffcd481926abbcead95448e85b55f0a74114ba3b66fb5`
- POST HMAC metadata SHA-256:
  `6586b965a713ee64d9e9434fb99d48c74c465f720c4dd84cfaf5442150b27a80`
- Entry VA: `0xfffffff00aeed488`
- Reset cave VA: `0xfffffff00aeed500`
- Reset delay: `6` seconds

The first packaging and the independent `entry-reset-6-repro` packaging
produced byte-identical base, payload and final boot images. The entry-probe
verifier passed, including the branch, the 64-byte reset cave, byte identity
between boot ramdisk and payload, and POST HMAC metadata.

## Offline checks

- `verify-darwinboot-stage-probe.py`: PASS
- `verify-m5-entry-probe.py --probe reset --reset-delay 6`: PASS
- `verify-m5-adt.py`: PASS
- ADT nodes: `20`
- ADT root: `/device-tree`
- ADT SHA-256:
  `e1b2ae5fd78eead5b243ef27a96bf8e2df780da1e8dc63c554a892835f8e09db`
- RAMDisk, trustcache and root-policy placeholders are zeroed
- Repeated packaging: byte-identical

The evidence is recorded in
`docs/evidence/M5-UEFI-STAGE-PROBE.json`.

## Device test pending

No device operation was performed for this image. The previous single-use
`fastboot boot` authorization was consumed by the twenty-second entry-reset
attempt, so a new explicit authorization is required before booting:

```text
fastboot boot D:\muyu\artifacts\m5-stage-probe-run-46589491990\entry-reset-6\muyu-m5-entry-reset.img
```

The operator should report the bottom-edge blocks and whether the top green
`DarwinEnter` bar appears. A successful stage-probe observation would narrow
the handoff failure, but M5 remains pending until XNU execution itself is
proven. Never use `fastboot flash`, erase, restore, format or relock for this
diagnostic.

## Safety

The diagnostic firmware is intended for a RAM-only boot after explicit user
authorization. It must not be followed by `fastboot flash`, erase, restore,
format or relock commands. A new authorization is required for each boot image.
