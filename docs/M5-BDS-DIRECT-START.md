# M5 BDS direct-start probe

**Status:** the callback-reorder image executed on the device and showed
yellow, orange, blue and cyan. It then printed
`DxeImageVerificationLib: image is not authorized by db!` and reset to HyperOS.
This proves that BDS found UniXNU but `LoadImage()` identified the source
buffer as a non-FV image and enforced the Secure Boot database policy. The
source now loads the same PE32 through a complete firmware-volume file device
path. M5 remains pending until the device proves that XNU executed.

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
   `StartUniXNUApplication()`.
3. Blue is painted at entry to `StartUniXNUApplication()`.
4. Cyan is painted after `GetSectionFromAnyFv()` finds UniXNU's
   `EFI_SECTION_PE32`.
5. Magenta is painted after `LoadImage()` accepts that source buffer.
6. White is painted immediately before `StartImage()`.

The patch does not construct a device path from BDS's loaded-image handle.
UniXNU still scans all SimpleFileSystem handles for its configuration and
payload. The direct start now runs before the Qualcomm
`DeviceBootManagerAfterConsole()` implementation, which creates and signals
the SD-card init event. If UniXNU returns, BDS still executes that callback and
retains the existing Android fallback.

Each left-edge block remains visible for at least 750 ms. The UniXNU
application-entry top bar now remains visible for five seconds before the menu
or loader can repaint it. The two indicators are independent: the left blocks
locate firmware-side progress, while the top blocks locate application-side
progress.

The callback-reorder patch SHA-256 is
`216b6bfe3064c1e4c5b9f0659e9c9f0fd38b68a37e0922c8a4b5e8d27d958a03`.
Forward application, static verification, reverse restoration and clean-tree
checking pass against the pinned Mu-Silicium checkout.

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

## Six-stage offline build

Hosted run `46603954348` completed successfully from
`f4ba29d5945b58008b96155407f7988db9ff8e19`. Artifact
`muyu-uefi-fd-46603954348-1` is artifact ID `15465197200`; its ZIP is
`4495471` bytes with SHA-256
`1ddc02c1ad3c9fa74e217579eba65b545e4e07631fd934a1a2f5aed78627a902`.
All `28/28` entries in `SHA256SUMS.txt` pass.

- UEFI FD SHA-256:
  `c84a72b89b4eaba309578e46aaec619447777f48d6b7c4fdafe87b9356ade230`
- UEFI boot image SHA-256:
  `e61024971a88919e34ea7d91261a429736a822375cbee8a40350360337a8eda1`
- Patched `BootManager.c` SHA-256 on Linux/LF:
  `61e6248e2cdac33d0a7993b8db05c075d04c8e4a625a60269ff82cb41c517054`
- Patched `BootManagerLib.inf` SHA-256 on Linux/LF:
  `0e0a415ccc1d459a9366fa0353d203ec459a99bccfd63d782ed752b1189d874a`

The verified UEFI boot image was composed with the existing verified payload
and the six-second XNU entry-reset probe. The RAM-only candidate is:

`D:\muyu\artifacts\m5-six-stage-run-46603954348\entry-reset-6\muyu-m5-entry-reset.img`

- Bytes: `101609472`
- SHA-256:
  `f492b81bc816b48babb0466e4a1cbf33f838bfbae304f80bff149fc716911713`
- Payload SHA-256:
  `5fe7006a10d40c55fdabaf2480996fcb97ac91c1ce00ec55c01bb699bf227816`
- Embedded kernel SHA-256:
  `13ee82f5f41835cfff8ffcd481926abbcead95448e85b55f0a74114ba3b66fb5`

The firmware verifier, BDS verifier, entry-probe verifier and ADT verifier all
pass. Two independent compose/prepare passes produced byte-identical base,
payload and final boot images. Exact provenance is in
`docs/evidence/M5-BDS-SIX-STAGE.json`.

## Six-stage device result

The authorized RAM-only boot ran at `2026-12-01T16:16:05+08:00`. Fastboot
reported `Sending OKAY`, `Booting OKAY`, exit `0`, and `2.966` seconds total.
The user observed yellow and orange left-edge stages. No blue, cyan, magenta or
white stage appeared, the green top-edge bar did not appear, and the tablet
flickered and rebooted to HyperOS.

This places the failure after the orange marker and before the blue marker.
The next operation in the six-stage image was the Qualcomm
`DeviceBootManagerAfterConsole()`. Its source creates and signals the SD-card
init event before returning. The callback-reorder source moves
`StartUniXNUApplication()` ahead of that callback and executes the callback
only if UniXNU returns.

## Callback-reorder offline build

Hosted run `46606578784` completed successfully from
`51753ce1c1e7c7f568b51b1176c4c717915c3925`. Artifact
`muyu-uefi-fd-46606578784-1` passed all `28/28` SHA-256 entries and has archive
SHA-256
`71fe071c114b122ba871ef937b50706d9289b209243b54f774ff48a19058fc47`.
The verified firmware hashes are:

- FD SHA-256:
  `936edceeb81fc9064b9dead6aa6025a0d24a54088f1a0899e057029d3b1e12d7`
- UEFI boot image SHA-256:
  `3a62bd533711810f311a138989f3759f9d78393ec00a32d20790cc6d9e9676a8`
- Patched `BootManager.c` SHA-256:
  `034244538a166b7135684f350bb57c113562426d93a2688d11fd37173b27df50`

The new UEFI boot image was composed with the existing verified payload and
the six-second XNU entry-reset probe. The callback-reorder RAM-only candidate
is:

`D:\muyu\artifacts\m5-callback-reorder-run-46606578784\entry-reset-6\muyu-m5-entry-reset.img`

- Bytes: `101609472`
- SHA-256:
  `1ff7ac9bb98548c35dc94b63fb612e939ef5754015f757b70ac0538f9427ef41`
- Payload SHA-256:
  `5fe7006a10d40c55fdabaf2480996fcb97ac91c1ce00ec55c01bb699bf227816`
- Embedded kernel SHA-256:
  `13ee82f5f41835cfff8ffcd481926abbcead95448e85b55f0a74114ba3b66fb5`

The firmware, BDS, entry-probe and ADT verifiers pass. A second independent
compose/prepare pass produced byte-identical base, payload and final boot
images. Exact provenance is in
`docs/evidence/M5-BDS-CALLBACK-REORDER.json`.

## Callback-reorder device result

The authorized RAM-only image showed yellow, orange, blue and cyan left-edge
blocks. The next visible line was:

```text
DxeImageVerificationLib: image is not authorized by db!
```

The display then flickered and rebooted to HyperOS. No magenta or white block
and no green top-edge block appeared. This is the expected failure signature
for the old `FilePath=NULL + Buffer` load: the PE32 section was found, but the
Security2 handler classified its source as `IMAGE_UNKNOWN`, checked the
untrusted image against `db`, and returned access denied.

The patch now enumerates firmware-volume handles, reads the UniXNU PE32
section, builds `DevicePathFromHandle(FvHandle) + MEDIA_FW_VOL_FILEPATH`, and
passes that complete path with the source buffer to `LoadImage()`. The
Security2 handler can then classify the image as `IMAGE_FROM_FV`, whose
platform policy is `ALWAYS_EXECUTE`, without disabling image verification.

## FV-path offline build

Hosted run `46611349673` completed successfully from
`adc88bbbaf4008963c497ec76da5adedae8a8b23`. Artifact
`muyu-uefi-fd-46611349673-1` is artifact ID `15467777590`; it is `4496181`
bytes with SHA-256
`be6333e9bc0fa9126f7619bebe41acc2aa19b5afe032b8ebfdd9798510bb6c3e`.
All `28/28` entries in `SHA256SUMS.txt` pass.

The verified firmware hashes are:

- FD SHA-256:
  `83043e93eeffd33865798eb1c46307a36dba705b79e8e3b49e065fa30e7121ba`
- UEFI boot image SHA-256:
  `aabbc0e60e727498ee2eee916c45af0594d561a6e9ea3fff3806570ff58feefd`
- FV-path patch SHA-256:
  `ea7e326c2330b82b2117bc3eddd1f60bec807875deafc379b22948fb22346f9e`
- BDS verification report SHA-256:
  `b561848709b036092b3ce81b7bcbd22675f5ae91f814df489d1b4928de9ea65c`

The new UEFI boot image was composed with the existing verified payload and
the six-second XNU entry-reset probe. The FV-path RAM-only candidate is:

`D:\muyu\artifacts\m5-fv-path-run-46611349673\entry-reset-6\muyu-m5-entry-reset.img`

- Bytes: `101609472`
- SHA-256:
  `db889d420747587ff7f2e8b3e20ef5ccbd24bc20a236a36140fc007a683fffdc`
- Payload SHA-256:
  `5fe7006a10d40c55fdabaf2480996fcb97ac91c1ce00ec55c01bb699bf227816`
- Embedded kernel SHA-256:
  `13ee82f5f41835cfff8ffcd481926abbcead95448e85b55f0a74114ba3b66fb5`

The firmware, BDS, entry-probe and ADT verifiers pass. A second independent
compose/prepare pass reproduced the base, payload and final boot image
byte-for-byte. Exact provenance is in
`docs/evidence/M5-BDS-FV-PATH.json`.

## Device decision

| Observation | Interpretation |
| --- | --- |
| No left-edge blocks | BDS did not enter `PlatformBootManagerAfterConsole()`, or no GOP was available |
| One yellow left block | The callback was entered; a console-setup callback before orange did not complete |
| Yellow and orange | Console setup completed; `StartUniXNUApplication()` did not reach its first statement |
| Three blocks through blue | `StartUniXNUApplication()` was entered; the PE32 section lookup did not complete |
| Four blocks through cyan | The UniXNU PE32 section and its FV path were found; `LoadImage()` failed or did not return |
| Five blocks through magenta | `LoadImage()` succeeded; `StartImage()` was not reached |
| Six blocks through white | `StartImage()` was called |
| Six left blocks, no green top block | UniXNU did not reach its first application statement |
| One green top block held for five seconds | Direct start reached `UniXNUApplicationEntry()` |
| Two to four green top blocks | UniXNU progressed through boot entry, loader lookup or `Loader->Boot()` |
| Four dark-gray or green bottom blocks | DarwinBoot's patched `Boot()` was entered |
| Four green bottom blocks plus top bar | DarwinBoot reached `DarwinEnter` |
| Left blocks plus `muyu: UniXNU ...` text | The firmware-side status text confirms the corresponding failure |

## Next device action

The callback-reorder authorization is consumed. The FV-path candidate is
built, verified and ready for exactly one RAM-only `fastboot boot`. A fresh
explicit, single-use authorization is required before sending:

```powershell
D:\muyu\platform-tools\fastboot.exe -s 8c0eb373 boot D:\muyu\artifacts\m5-fv-path-run-46611349673\entry-reset-6\muyu-m5-entry-reset.img
```

## Safety

The test remains RAM-only. Each composed boot image requires a new explicit
single-use authorization. Never use `fastboot flash`, erase, restore, format or
relock for this diagnostic.
