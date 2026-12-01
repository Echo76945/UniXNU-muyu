# M5 BDS direct-start probe

**Status:** instrumented source patch and static verifier prepared; hosted build
and device test pending. M5 remains pending until the device proves that XNU
executed.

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
The first progress marker is placed before the other platform callbacks:

1. A yellow block at the top of the left edge proves that
   `PlatformBootManagerAfterConsole()` was entered.
2. A cyan block appears after `GetSectionFromAnyFv()` finds UniXNU's
   `EFI_SECTION_PE32`.
3. A magenta block appears after `LoadImage()` accepts that source buffer.
4. A white block appears immediately before `StartImage()`.

The patch does not construct a device path from BDS's loaded-image handle.
UniXNU still scans all SimpleFileSystem handles for its configuration and
payload. If the application returns, BDS continues to its existing Android
fallback.

Each left-edge block remains visible for at least 750 ms. The UniXNU
application-entry top bar now remains visible for five seconds before the menu
or loader can repaint it. The two indicators are independent: the left blocks
locate firmware-side progress, while the top blocks locate application-side
progress.

The patch SHA-256 is
`d70f75eec94456812e974071b32d6d39975a60c4ce688688f3c8c59ef9cba87f`.
`scripts/verify-bds-direct-unixnu-start.py` passes against the pinned
Mu-Silicium source under both CRLF conversion and simulated Linux line
endings.

## Device decision

| Observation | Interpretation |
| --- | --- |
| No left-edge blocks | BDS did not enter `PlatformBootManagerAfterConsole()`, or no GOP was available |
| One yellow left block | The BDS callback was entered; firmware-volume section lookup failed |
| Two left blocks, yellow and cyan | The UniXNU PE32 section was found; `LoadImage()` failed |
| Three left blocks, through magenta | `LoadImage()` succeeded; `StartImage()` is next |
| Four left blocks through white | `StartImage()` was called |
| Four left blocks, no green top block | UniXNU did not reach its first application statement |
| One green top block held for five seconds | Direct start reached `UniXNUApplicationEntry()` |
| Two to four green top blocks | UniXNU progressed through boot entry, loader lookup or `Loader->Boot()` |
| Four dark-gray or green bottom blocks | DarwinBoot's patched `Boot()` was entered |
| Four green bottom blocks plus top bar | DarwinBoot reached `DarwinEnter` |
| Left blocks plus `muyu: UniXNU ...` text | The firmware-side status text confirms the corresponding failure |

## Safety

The test remains RAM-only. Each composed boot image requires a new explicit
single-use authorization. Never use `fastboot flash`, erase, restore, format or
relock for this diagnostic.
