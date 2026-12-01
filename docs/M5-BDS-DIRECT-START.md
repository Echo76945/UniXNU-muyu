# M5 BDS direct-start probe

**Status:** the first BDS direct-start image executed on the device and showed
only its yellow stage-1 marker. A six-stage follow-up is prepared and statically
verified; its RAM-only device boot is pending. M5 remains pending until the
device proves that XNU executed.

## Observed failure

The authorized `46594841884` handoff-probe boot displayed the UEFI driver list,
QSEE/SMC errors and the Project Silicium logo, then reset to HyperOS. No top
handoff block appeared, including the stage-1 block at the first executable
statement of `UniXNUApplicationEntry()`.

The driver list did contain:

```text
Loading driver at ... UniXNUDxe.efi
```

This proves that `UniXNUDxe` was mapped, not that its entry point ran before
the platform BDS selected Android. The same platform family has a documented
BDS race: its fallback is selected before the registrar's `BootOrder` update is
visible. Building a device path from the BDS loaded-image handle is also not
reliable on those platforms.

## Change

`patches/uefi/muyu-bds-direct-unixnu-start.patch` starts the same
`UniXNU.efi` directly near the end of `PlatformBootManagerAfterConsole()`.
The follow-up uses six cumulative left-edge markers:

1. Yellow is painted at entry to `PlatformBootManagerAfterConsole()`.
2. Orange is painted after the platform console setup and immediately before
   `DeviceBootManagerAfterConsole()`.
3. Blue is painted at entry to `StartUniXNUApplication()`.
4. Cyan is painted after `GetSectionFromAnyFv()` finds UniXNU's
   `EFI_SECTION_PE32`.
5. Magenta is painted after `LoadImage()` accepts that source buffer.
6. White is painted immediately before `StartImage()`.

The patch does not construct a device path from BDS's loaded-image handle.
UniXNU still scans all SimpleFileSystem handles for its configuration and
payload. If the application returns, BDS continues to its existing Android
fallback.

Each left-edge block remains visible for at least 750 ms. The UniXNU
application-entry top bar now remains visible for five seconds before the menu
or loader can repaint it. The two indicators are independent: the left blocks
locate firmware-side progress, while the top blocks locate application-side
progress.

The six-stage patch SHA-256 is
`708693e74608f6219704e9cfc7fb4f2dd9e981c9ad4e213584caa0f2031097ee`.
`scripts/verify-bds-direct-unixnu-start.py` passes against the pinned
Mu-Silicium source under both CRLF conversion and simulated Linux line
endings.

## Offline build

Hosted run `46601198014` completed successfully from
`11c2aefd464cb35c476701b059e862dc1720fd40`. Artifact
`muyu-uefi-fd-46601198014-1` passed all `28/28` entries in
`SHA256SUMS.txt`.

- UEFI FD SHA-256:
  `7e4ce9764e1615f9bd9abc302ffbbafd4d05fcea16fba80023902f937c49cdb9`
- UEFI boot image SHA-256:
  `755f4a4541dda89ac41610bf53df39fceb0ae5af47fb37e86996f5a0747f221a`
- BDS verification source SHA-256:
  `f3667d942f2f2dac2e1d5fe1986509603bcdc6008cd957a503726806aa8745c1`

The verified UEFI boot image was composed with the existing verified payload
and the six-second XNU entry-reset probe. The final RAM-only candidate is:

`D:\muyu\artifacts\m5-bds-direct-start-run-46601198014\entry-reset-6\muyu-m5-entry-reset.img`

- Bytes: `101609472`
- SHA-256:
  `5d028d547e720032944ba4bb8c1b6654085314826145252658ca57e2b8908a44`
- Payload SHA-256:
  `5fe7006a10d40c55fdabaf2480996fcb97ac91c1ce00ec55c01bb699bf227816`
- Embedded kernel SHA-256:
  `13ee82f5f41835cfff8ffcd481926abbcead95448e85b55f0a74114ba3b66fb5`

The entry-probe and ADT verifiers pass. A second compose/prepare pass produced
byte-identical base, payload and final boot images. Exact provenance is in
`docs/evidence/M5-BDS-DIRECT-START.json`.

The authorized RAM-only boot ran at `2026-12-01T15:56:22.6819736+08:00`.
Fastboot reported `Sending OKAY`, `Booting OKAY` and exit `0`. ADB returned at
`2026-12-01T15:57:18+08:00` with boot ID
`b36cc390-937b-46fb-bdc3-c247d8c4cccb`, `sys.boot_completed=1` and
`ro.boot.bootreason=bootloader`. This proves that the new candidate executed.

The operator reported only the yellow stage-1 block. No cyan, magenta or white
block and no green top-edge block appeared. The display then flickered and the
tablet rebooted to HyperOS. This proves that
`PlatformBootManagerAfterConsole()` was entered, but the old four-stage probe
could not distinguish a fault before `StartUniXNUApplication()` from failure
inside the firmware-volume lookup.

## Device decision

| Observation | Interpretation |
| --- | --- |
| No left-edge blocks | BDS did not enter `PlatformBootManagerAfterConsole()`, or no GOP was available |
| One yellow left block | The callback was entered; a console-setup callback before orange did not complete |
| Yellow and orange | Console setup completed; the device after-console callback or the transition to direct start did not complete |
| Three blocks through blue | `StartUniXNUApplication()` was entered; the PE32 section lookup did not complete |
| Four blocks through cyan | The UniXNU PE32 section was found; `LoadImage()` failed or did not return |
| Five blocks through magenta | `LoadImage()` succeeded; `StartImage()` was not reached |
| Six blocks through white | `StartImage()` was called |
| Six left blocks, no green top block | UniXNU did not reach its first application statement |
| One green top block held for five seconds | Direct start reached `UniXNUApplicationEntry()` |
| Two to four green top blocks | UniXNU progressed through boot entry, loader lookup or `Loader->Boot()` |
| Four dark-gray or green bottom blocks | DarwinBoot's patched `Boot()` was entered |
| Four green bottom blocks plus top bar | DarwinBoot reached `DarwinEnter` |
| Left blocks plus `muyu: UniXNU ...` text | The firmware-side status text confirms the corresponding failure |

## Safety

The test remains RAM-only. Each composed boot image requires a new explicit
single-use authorization. Never use `fastboot flash`, erase, restore, format or
relock for this diagnostic.
