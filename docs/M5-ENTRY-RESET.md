# M5 XNU entry reset diagnostic

**Status:** prepared and offline-verified; RAM-only device boot awaits explicit
user authorization.

## Why this probe exists

The entry-fill image attempted to paint the splash framebuffer at
`0xE3940000`, size `3200x2136`, and park at XNU entry. Fastboot accepted the
image, but no green panel appeared and the device returned to HyperOS. That
result cannot distinguish these cases:

- XNU entry was not reached;
- XNU entry was reached, but the fixed framebuffer address was not writable
  through the inherited MMU state;
- the probe faulted before it could park.

The reset probe removes the framebuffer dependency.

## Injected behavior

The original XNU entry instruction is replaced by a branch to a verified
zero-padding cave. The cave code:

1. reads `CNTPCT_EL0` and adds six seconds of ticks at 19.2 MHz;
2. polls `CNTPCT_EL0` until the deadline;
3. loads PSCI `SYSTEM_RESET` (`0x84000009`);
4. clears `x1` through `x3` and issues `smc #0`;
5. parks if the reset unexpectedly returns.

The sequence contains no framebuffer write and no MMU transition. A device
reset at the injected delay proves that the XNU entry instruction executed.
The prior entry-fill run did not reset at this time; it returned only after
roughly one minute.

## Offline identity

- Boot image:
  `D:\muyu\artifacts\m5-run-46556185903\entry-reset\muyu-m5-entry-reset.img`
- Bytes: `101609472`
- SHA-256:
  `19fa87b2bb77eb0ba15c7aeb56db0173b038837a57ea0e500370a623e3cd48a6`
- Payload:
  `D:\muyu\artifacts\m5-run-46556185903\entry-reset\muyu-m5-entry-reset-payload.img`
- Payload SHA-256:
  `5fe7006a10d40c55fdabaf2480996fcb97ac91c1ce00ec55c01bb699bf227816`
- Patched embedded kernel SHA-256:
  `13ee82f5f41835cfff8ffcd481926abbcead95448e85b55f0a74114ba3b66fb5`
- POST HMAC metadata SHA-256:
  `6586b965a713ee64d9e9434fb99d48c74c465f720c4dd84cfaf5442150b27a80`
- XNU entry VA: `0xfffffff00aeed488`
- Entry cave VA: `0xfffffff00aeed500`
- Reset delay: 6 seconds

The UEFI kernel field remains unchanged:

- Bytes: `3031699`
- SHA-256:
  `5c0b016a771315fea790e595e5ef0d45c45c14a47007a4e7a27b8007bdd347ec`

A second independent packaging pass produced the same payload and boot hashes.
The verifier confirms the entry branch, the 64-byte probe body, the embedded
kernel's HMAC metadata, and byte identity between the boot ramdisk and payload.

## Device test

The only allowed operation is:

```text
fastboot boot D:\muyu\artifacts\m5-run-46556185903\entry-reset\muyu-m5-entry-reset.img
```

This is RAM-only and requires explicit user authorization.

Decision rule:

- A reset near the injected six-second delay, followed by the normal Android
  boot, proves XNU entry execution and satisfies M5's kernel-execution
  criterion.
- A reset after roughly one minute matches the prior bootloader timeout and is
  not evidence of XNU entry.
- No reset does not prove entry execution and requires a different handoff
  diagnostic.

Never use `fastboot flash`, erase, restore, or relock for this diagnostic.
