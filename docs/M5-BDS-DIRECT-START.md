# M5 BDS direct-start probe

**Status:** source patch and static verifier prepared; hosted build and device
test pending. M5 remains pending until the device proves that XNU executed.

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
`UniXNU.efi` directly at the end of
`PlatformBootManagerAfterConsole()`:

1. `GetSectionFromAnyFv()` reads UniXNU's `EFI_SECTION_PE32`.
2. `LoadImage()` receives that source buffer directly.
3. `StartImage()` enters `UniXNUApplicationEntry()`.

The patch does not construct a device path from BDS's loaded-image handle.
UniXNU still scans all SimpleFileSystem handles for its configuration and
payload. If the application returns, BDS continues to its existing Android
fallback.

The patch SHA-256 is
`12198db48e90c46ae405c587e74cee4f302a4b677adcba355aabc73b97e5d3a9`.
`scripts/verify-bds-direct-unixnu-start.py` passes against the pinned
Mu-Silicium source under both CRLF conversion and simulated Linux line
endings.

## Device decision

| Observation | Interpretation |
| --- | --- |
| One green top block | Direct start reached `UniXNUApplicationEntry()` |
| Two to four green top blocks | UniXNU progressed through boot entry, loader lookup or `Loader->Boot()` |
| Four dark-gray or green bottom blocks | DarwinBoot's patched `Boot()` was entered |
| Four green bottom blocks plus top bar | DarwinBoot reached `DarwinEnter` |
| No block, but `muyu: UniXNU ...` text | The direct-start path ran and reported the load/start status |
| No block and no text | Direct start did not execute or console output was unavailable |

## Safety

The test remains RAM-only. Each composed boot image requires a new explicit
single-use authorization. Never use `fastboot flash`, erase, restore, format or
relock for this diagnostic.
