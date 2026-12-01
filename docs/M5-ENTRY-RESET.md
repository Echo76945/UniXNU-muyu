# M5 XNU entry reset diagnostic

**Status:** four RAM-only boots were accepted without attributable XNU
execution evidence. The six-second and twenty-second reset probes both returned
to Android with effectively the same pre-kernel delay. The twenty-second probe
therefore did not control the reboot timing, so the reset cannot be attributed
to the XNU entry code. M5 remains pending.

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

## Device test result

The single authorized operation was executed:

```text
fastboot boot D:\muyu\artifacts\m5-run-46556185903\entry-reset\muyu-m5-entry-reset.img
```

Results:

- Command started: `2026-12-01T13:42:15.557+08:00`
- Serial: `8c0eb373`
- Fastboot reported `Sending OKAY`, `Booting OKAY`, exit `0`
- Fastboot returned: `2026-12-01T13:42:18.324+08:00`
- Fastboot and ADB were both absent at `13:42:23.029`
- ADB returned at `13:43:09.396`, `53.839` seconds after the command started
- Android `/proc/stat btime` was `2026-12-01T13:42:55.000+08:00`,
  `39.443` seconds after the command started
- Android's first event-log timestamp was `13:43:00.689` with an uptime of
  `5.630` seconds, which independently places kernel start at about
  `13:42:55.059`
- Android reported `sys.boot_completed=1` and
  `ro.boot.bootreason=bootloader`
- The reset was not directly observed, and its six-second origin is not proven

The host log is
`D:\muyu\artifacts\m5-run-46556185903\m5-entry-reset-boot-attempt-20261201-1342.txt`
with SHA-256
`073c9eec5110edc1f998f157534378faecfaa429dbdc0f7260b9db95b0304b74`.

Decision rule:

- A reset near the injected six-second delay, followed by the normal Android
  boot, proves XNU entry execution and satisfies M5's kernel-execution
  criterion.
- A reset after roughly one minute matches the prior bootloader timeout and is
  not evidence of XNU entry.
- No reset does not prove entry execution and requires a different handoff
  diagnostic.

The earlier assumption that Android returning after roughly one minute meant
that no six-second reset occurred was incorrect. Android itself takes time to
boot, so the ADB return time is not the reset time.

## Differential probe

An offline-generated control probe moves the same reset from six seconds to
twenty seconds:

- Boot image:
  `D:\muyu\artifacts\m5-run-46556185903\entry-reset-20\muyu-m5-entry-reset.img`
- Bytes: `101609472`
- SHA-256:
  `2f84324c4c030c4e44a64f43fc5ba37e4f3af232b2678d0e8ea97d965985cb31`
- Payload SHA-256:
  `4b831f4cd4c24944736175f109af91b18d6dfdf160a4204708e5009bf089bb94`
- Patched kernel SHA-256:
  `23ad8fbef04ec8c2407d5222dae0bae15de7c72b9239f7ba78f3cfad7aac1742`
- Delay: `20` seconds (`384000000` ticks at `19.2 MHz`)
- Entry and cave VAs are unchanged
- A second independent packaging pass reproduced the same payload and boot hashes

The image was offline-verified and then booted once under explicit
single-operation authorization. Results:

- Command started: `2026-12-01T13:58:23.097+08:00`
- Serial: `8c0eb373`
- Fastboot reported `Sending OKAY`, `Booting OKAY`, exit `0`
- Fastboot returned: `2026-12-01T13:58:25.873+08:00`
- ADB device returned: `2026-12-01T13:59:16.317+08:00`
- Android `/proc/stat btime` was `2026-12-01T13:59:02.000+08:00`,
  `38.903` seconds after the command started
- The six-second probe's corresponding delay was `39.443` seconds
- Twenty-second minus six-second delay: `-0.540` seconds
- Android reported `sys.boot_completed=1` and
  `ro.boot.bootreason=bootloader`
- Boot ID: `c3de4560-b656-48d3-878b-34f6bff0ffd5`
- The reset remained unattributed

The twenty-second image did not shift Android kernel start about fourteen
seconds later. Matching pre-kernel timing shows that the reboot was not
controlled by this reset probe. It does not establish whether the six-second
probe executed, and it is not evidence that XNU loaded or ran.

Host logs:

- `D:\muyu\artifacts\m5-run-46556185903\m5-entry-reset-20-boot-attempt-20261201-1358.txt`
  - SHA-256:
    `b96f75aa371f35add3335545c243a27b675136ac3046ca4b34dc935202f2037b`
- `D:\muyu\artifacts\m5-run-46556185903\m5-entry-reset-20-observation-20261201.txt`
  - SHA-256:
    `6118c0d6e0c1a71b9a4a1c66c69558edabe83f2175533cf4b65dd395d12c0ece`

The single-use authorization has been consumed. A future device operation
requires a new explicit authorization. The next diagnostic must observe the
UEFI-to-XNU handoff before control reaches XNU entry, rather than infer it from
a later Android reset.

Never use `fastboot flash`, erase, restore, or relock for this diagnostic.
