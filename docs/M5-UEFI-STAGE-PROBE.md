# M5 UEFI stage probe

**Status:** implementation prepared; hosted firmware build and device
observation pending.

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

## Safety

The diagnostic firmware is intended for a RAM-only boot after explicit user
authorization. It must not be followed by `fastboot flash`, erase, restore,
format or relock commands. A new authorization is required for each boot image.
