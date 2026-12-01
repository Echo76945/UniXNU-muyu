# M5 ADT handoff verification

**Status:** PASS for the offline ADT, kernel, trust-cache, root-policy, and
packed-Data-seed checks. This does not prove that the physical UEFI memory map
allows the requested window allocation or that XNU executes.

## Method

`scripts/verify-m5-adt.py` independently traverses the FAT32 payload and applies
the same structural rules used by DarwinBoot commit
`5243c68ec332a227fe3680cd5da6d5a0e127035c`:

- every ADT node is bounded and consumes the whole file;
- `/device-tree/chosen/memory-map` owns the handoff placeholders;
- each placeholder is exactly sixteen zero bytes;
- the Data seed is validated as `DBRDISK1` and uses `PackedRAMDisk`;
- the TrustCache bundle uses the module and strictly sorted entry format from
  `ValidTrustCaches`;
- the root-policy sidecar has a valid `VROOTB01` header;
- the kernel's root Mach-O segments fit the requested window;
- the placed kernel, ADT, packed Data seed, trust cache, and root policies fit
  below the window's two-MiB safety margin.

Run:

```powershell
python scripts\verify-m5-adt.py `
  --payload D:\muyu\artifacts\m5-run-46556185903\m5-outputs-plain\payload\payload.img
```

## Verified payload

- Payload bytes: `98566144`
- Payload SHA-256:
  `cc1afd96c793b63aeb046789f473d3a7006db23fe7070519aef0e4cc41eb80af`
- ADT bytes: `13420`
- ADT SHA-256:
  `e1b2ae5fd78eead5b243ef27a96bf8e2df780da1e8dc63c554a892835f8e09db`
- ADT nodes: `20`
- Root path: `/device-tree`

The ADT has:

- `/device-tree/chosen/darwinboot-memory-size = 0x130000000`
- no `darwinboot-memory-excluded` property
- no `darwinboot-loader-inputs` property
- one empty `PackedRAMDisk` placeholder
- one empty `TrustCache` placeholder
- one empty `RootPolicies` placeholder

With no excluded-range property, DarwinBoot takes the contiguous
`AllocateWindow` path and owns a `5100273664`-byte window.

## Sidecars

Data seed:

- Format: `DBRDISK1`
- Packed bytes: `1499264`
- Logical bytes: `214748364800` (200 GiB)
- Extents: `6`
- SHA-256:
  `258aa0382637b950b18116c0d7a96b0f40182c645f787a9b948bf20b00ceab80`

The packed form is required here. Dense expansion would exceed the 4.75-GiB
window.

Trust cache:

- Bytes: `88308`
- Modules: `2`
- Entries: `3547` and `130`
- SHA-256:
  `dc655bcb2ddfaea214f9ec83659b3fc8d8b658bafac2b5a004fb4179a25c89bf`

Root policies:

- Bytes: `1152`
- Version: `1`
- Policies: `2`
- SHA-256:
  `e0787c6c86441714f090642594c97dee5b8bfb472278823bcde1cfa9a8a3b46b`

## Kernel placement

- Embedded kernel bytes: `95780864`
- Embedded kernel SHA-256:
  `3eb44c45f18dc96f9602c387a751a314490291b03fd20dd949044f937e47fc87`
- Root base: `0xfffffff007004000`
- Root entry: `0xfffffff00aeed488`
- Root span: `95780864` bytes
- Estimated placed image: `97419264` bytes
- Window check headroom after the two-MiB margin: `5000757248` bytes

`unixnu.toml` defaults to entry `xnu`, with
`Payloads/kernel.macho` and `Payloads/scratch-data.img`.

## Remaining uncertainty

These checks rule out malformed ADT properties, an invalid trust-cache bundle,
an accidentally dense 200-GiB RAM disk, and an undersized static placement.
They cannot validate the physical device's UEFI memory map or prove jump-to-XNU
execution. The subsequent twenty-second entry-reset differential did not
produce the expected timing shift, so it also did not prove jump-to-XNU
execution. M5 remains pending.
