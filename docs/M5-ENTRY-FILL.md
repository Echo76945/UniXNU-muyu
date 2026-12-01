# M5 XNU entry-fill diagnostic

**Status:** device-tested without a green panel; XNU entry remains unproven.

## Why this image exists

The original M5 candidate was sent with `fastboot boot` at
`2026-12-01T13:18:15+08:00`. Fastboot reported both `Sending` and `Booting` as
`OKAY`, but the device returned to HyperOS with
`ro.boot.bootreason=bootloader`. The operator saw black scrolling text before
the automatic restart, which may have been XNU console output, but that
observation was not independently attributable.

The only attached photograph after the attempt has SHA-256
`0b2e25b6cf2a5e4500f6c7585440b473f7f1c47e411800c58b343b27df26e754`
and EXIF time `2026-11-30 22:09:34`. It is byte-identical to the archived M4
`Project Silicium` photograph and is therefore excluded from M5 evidence.

## Diagnostic behavior

The XNU entry instruction is redirected to a verified zero-padding cave. The
injected AArch64 sequence writes `0xFF00FF00` across the physical splash
framebuffer at `0xE3940000`, size `3200x2136`, then parks:

```text
mov x1, #0xE3940000
mov x2, #0x1A13000
mov w6, #0xFF00FF00
loop:
  stp w6, w6, [x1], #8
  subs x2, x2, #8
  b.hi loop
dsb sy
park:
  wfe
  b park
```

This bypasses the kernel's MMU, console, and panic paths. A solid green panel
therefore proves two things at once:

- the XNU kernel entry actually executed;
- the handed-over splash framebuffer is physically reachable.

The probe parks before the rest of XNU runs. It is not a normal-boot candidate.

## Offline identity

- Boot image:
  `D:\muyu\artifacts\m5-run-46556185903\entry-fill\muyu-m5-entry-fill.img`
- Bytes: `101609472`
- SHA-256:
  `e274df744a1c78263d4e8599ae188f3041228065c6f478e2542835f79d0e54ae`
- Payload:
  `D:\muyu\artifacts\m5-run-46556185903\entry-fill\muyu-m5-entry-fill-payload.img`
- Payload SHA-256:
  `460d7bac075d6ae08dfc86c65aa68dba0553eb105dd073dd030c3a62288dca5a`
- Patched embedded kernel SHA-256:
  `7c6c930c89fdea7e9dd380b6b8ee32ec12430ef38224bb5f9ad9b125d53bd63a`
- XNU entry VA: `0xfffffff00aeed488`
- Entry cave VA: `0xfffffff00aeed500`

The UEFI kernel field is unchanged from M4/M5:

- Bytes: `3031699`
- SHA-256:
  `5c0b016a771315fea790e595e5ef0d45c45c14a47007a4e7a27b8007bdd347ec`

The boot ramdisk is byte-identical to the new FAT32 payload. The source kernel's
cryptographic POST HMAC was regenerated, and a second sealing pass is
byte-for-byte idempotent.

## Device test

The authorized RAM-only operation was:

```text
fastboot boot D:\muyu\artifacts\m5-run-46556185903\entry-fill\muyu-m5-entry-fill.img
```

Fastboot accepted the image at `2026-12-01T13:34:46+08:00`:

```text
Sending 'boot.img' (99228 KB)                      OKAY [  2.496s]
Booting                                            OKAY [  0.185s]
Finished. Total time: 2.723s
```

No sustained green panel was captured. Fastboot and ADB were both absent 12
seconds after the command returned, but ADB had returned by `13:35:39`, and
Android reported an uptime starting at `13:35:47`. The device therefore reset
and returned to HyperOS without establishing that the XNU entry executed.

Decision rule:

- This attempt does not prove XNU entry execution.
- No sustained green panel means the entry was not reached or the fixed
  framebuffer address/geometry is not usable on this boot path.
- A transient green flash is weaker evidence and should be repeated or
  photographed before M5 is marked PASS.

The next diagnostic removes the framebuffer dependency and is documented in
`docs/M5-ENTRY-RESET.md`. Never use `fastboot flash`, erase, restore, or relock
for these diagnostics.
