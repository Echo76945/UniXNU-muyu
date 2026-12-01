# M5 pre-DarwinBoot handoff probe

**Status:** source patch and static verifier prepared; hosted build pending.
M5 remains pending until the physical device proves that XNU executed.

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
redraws its screen.

| Top-edge observation | Last proven stage |
| --- | --- |
| No top blocks | `UniXNU.efi` application entry did not run |
| 1 green | `UniXNUApplicationEntry()` ran |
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
- Static verifier: `scripts/verify-unixnu-handoff-probe.py`
- Hosted workflow: `.github/workflows/build-muyu-firmware.yml`

The patch adds `UniXNUHandoffProbe()`, calls it from the application entry, from
`UniXNUBootEntry()`, after loader-protocol lookup, and immediately before
`Loader->Boot()`. The workflow applies and verifies the patch, includes the new
source in `unixnu.diff`, and uploads
`unixnu-handoff-probe-verification.json` with the firmware artifact.

## Safety

Building and inspecting this image is offline work. Running it requires a new,
explicit single-use authorization for `fastboot boot`. Never use
`fastboot flash`, erase, restore, format or relock for this diagnostic.
