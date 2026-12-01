# M5 offline build evidence

**Status:** offline package verified; two device boots were accepted without
attributable XNU evidence. The entry-fill image produced no green panel. A
reset-based entry diagnostic is prepared.

This evidence proves that the successful GitHub Actions outputs were downloaded,
authenticated, decrypted, cross-checked, and packed into a RAM-only Android boot
image. It does not prove that XNU loaded or executed on the device.

The subsequent RAM-only boot was accepted by fastboot at
`2026-12-01T13:18:15+08:00`, but the device returned to HyperOS and reported
`ro.boot.bootreason=bootloader`. The photograph supplied after the attempt was
the already-archived M4 image from `2026-11-30 22:09:34`; its SHA-256 and EXIF
time are unchanged, so it cannot establish this run's XNU behavior.

The authorized entry-fill boot at `2026-12-01T13:34:46+08:00` was also accepted
by fastboot. It attempted to paint the physical splash framebuffer green and
park at XNU entry, but no sustained green panel was captured. The device reset
and returned to HyperOS. This is ambiguous between entry not being reached and
the fixed framebuffer handoff being unusable, so M5 remains pending.

## Source run

- Workflow run: `46556185903`
- Attempt: `2`
- Conclusion: `success`
- Source SHA: `ff49bfc1332f7a640b7dfb001224aa4e70cf8924`
- URL: <https://github.com/Echo76945/UniXNU-muyu/actions/runs/46556185903>

## Artifact authentication

Encrypted output artifact:

- Name: `muyu-m5-outputs-encrypted-46556185903-2`
- Artifact ID: `15449845561`
- Bytes: `56850939`
- SHA-256:
  `2d4d1145291ea2ab54911c71bbb0330dbc68a5e553882aae766fb159dadcb7be`

The downloaded ZIP hash matched the GitHub artifact digest. The embedded
encrypted tar hash also matched its exported checksum:

- Encrypted tar bytes: `56833184`
- SHA-256:
  `c6571b2eb68bd0222e2031473327ba8441cbda0fbc79ca430e751a19fb202cf5`

The encrypted tar decrypted successfully with the existing local passphrase.
The plaintext tar is `56833165` bytes with SHA-256
`5a1d045f04743a6324f89dc0fc61b12824f66c7d5541fe911ef0ef98d7b2972b`.

## Kernel and payload

Exported kernel:

- Bytes: `95780864`
- SHA-256:
  `859ee136674f85ce2b729a8ddc37b82310b8519cfec697f46591aad364dfe218`
- Mach-O type: `MH_FILESET`
- Architecture: `arm64e`
- Candidate hash in `kernel.json` matches the file.

Exported payload:

- Bytes: `98566144`
- SHA-256:
  `cc1afd96c793b63aeb046789f473d3a7006db23fe7070519aef0e4cc41eb80af`
- Hash in `payload.json` matches the file.

An independent FAT32 traversal of `payload.img` found:

- Embedded `Payloads/kernel.macho`:
  `3eb44c45f18dc96f9602c387a751a314490291b03fd20dd949044f937e47fc87`
- ADT `kernel.macho.adt`:
  `e1b2ae5fd78eead5b243ef27a96bf8e2df780da1e8dc63c554a892835f8e09db`
- Trust cache:
  `dc655bcb2ddfaea214f9ec83659b3fc8d8b658bafac2b5a004fb4179a25c89bf`
- Data seed `scratch-data.img`:
  `258aa0382637b950b18116c0d7a96b0f40182c645f787a9b948bf20b00ceab80`

Those values match `payload.json` and the separately verified Data seed
provenance.

## RAM-only boot image

The generated candidate is:

`D:\muyu\artifacts\m5-run-46556185903\boot\muyu-m5-uefi-xnu.img`

- Bytes: `101609472`
- SHA-256:
  `eddc01aa0512df7ca03ac770d2b27a188b3c173cfbbbf403d5bcb3d863265deb`
- Container: Android boot image v4
- Header bytes: `1584`
- Kernel field bytes: `3031699`
- Ramdisk bytes: `98566144`
- Signature area: `4096` zero bytes

The kernel field is byte-identical to the M4 image that already reached the
Mu-Silicium UEFI screen:

- Kernel field SHA-256:
  `5c0b016a771315fea790e595e5ef0d45c45c14a47007a4e7a27b8007bdd347ec`
- FD SHA-256:
  `e31b5655d8232cc96d023b360779f5f7a291f9081752320623b325fb36d17a2f`
- DTB SHA-256:
  `8c3c3d458d6aba40017d6ef230fca0b5bfbf858b3af312f5b474243bce6de535`

The ramdisk is byte-identical to the verified `payload.img`.

## Known pre-boot caveat

`kernel.json` still records:

- `loadable: false`
- `mapping_complete: false`
- `runtime_qualified: false`
- `missing` entries: `2`
- `stubbed` entries: `19`

These are prelink metadata values, not device results. The next RAM-only boot is
therefore a diagnostic test of whether the candidate reaches XNU execution. M5
must remain incomplete unless the device produces attributable evidence.

## Next device operation

The original candidate and entry-fill boots were attempted without attributable
XNU evidence. The next diagnostic uses:

```text
fastboot boot D:\muyu\artifacts\m5-run-46556185903\entry-reset\muyu-m5-entry-reset.img
```

This entry-reset image is RAM-only and does not flash a partition. At XNU entry
it waits six seconds using `CNTPCT_EL0`, then issues PSCI `SYSTEM_RESET`. It
requires explicit user authorization before execution. Do not use
`fastboot flash`, erase, restore, or relock commands. Full details are in
`docs/M5-ENTRY-RESET.md`.
