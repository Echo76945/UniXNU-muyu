# GM171 v3 userdata and fresh 8 GiB Data

## Result

The board selects userdata by omitting `muyu-root-partition` and enabling
`sheng-data-persist=2`. ShengUfs places the SHNGROOT windows at the start of
userdata and the persistent Data overlay below its 1 GiB tail reserve.
The install image adds `data-reset=1`. Subsequent boots use the normal image
to resume the same seed's overlay.

Fresh Data was generated successfully by GitHub macOS run
<https://github.com/Echo76945/UniXNU-muyu/actions/runs/50831672928>.
The APFS container and packed-disk logical size are both 8589934592 bytes.
The packed seed has six extents, is 1265792 bytes, and has SHA-256
`0e3705bc08c4bb2e7816c4686ac405cacfbacbf264f677b769cf75a7fc0c464e`.
Its Data volume UUID is `58B481F8-4243-4430-BF60-DDD1638D4C6E`.
The first-install setup flow is retained.

## Boot Images

Workspace paths are relative to `D:/muyu-handoff-20261213`.

| File under `02-img/gm171-v3-userdata-8g/` | SHA-256 |
| --- | --- |
| `gm171-v3-userdata-8g-install-reset.img` | `3dc0d32c01cbddd0ee1a7193d07f6bb4c4b664cd375603803727ec2e010ec415` |
| `gm171-v3-userdata-8g-normal.img` | `b0a3abefc5a13e9ffd0ef187118d3ec571b4debac7aecbe2d55adc7f0c42ae0d` |

Each image is 130981888 bytes. The default console entry has 963 argument
bytes for install and 950 for normal boot. Both use the fresh seed above.
FAT file readback and Android boot image ID checks passed.

The selected template is the donor-derived v3 that the user observed reaching
the lock screen, SHA-256
`db456a23fae86cceae798b13a9fa7242eb8315fb763fe76cc78262e4778d3ab6`.
The UEFI field, donor kernel, GPU addon, root policy, and trust sidecars are
byte-identical to that template. The changed FAT files are the menu and seed.
The new storage configuration still requires device boot validation.

This packaging choice retains the template's historical 2 GiB ADT `dram-size`
and 4.75 GiB DarwinBoot window. The new 8 GiB quantity describes Data capacity.
The separate compatibility-rebuilt kernel remains a separate candidate.

## Root Image

The existing file `07-dataseed/muyu-24A446-root-unixnu.sparse.img` is suitable
for flashing to userdata. The manifest offsets are partition-relative.
Its filename records the previous deployment target.

- Sparse bytes 14732311348, SHA-256
  `2b56872e4407ea0e5b22fd71eec6e32d4225574f995e42828d9b7c87bb5174e9`.
- Decoded bytes 15753805824, SHA-256
  `981110dacccc9ee7fc6778b2b13a83473856665770aea929edf933b499677694`.
- All four manifest windows passed full content SHA-256 verification.
- OS APFS volume UUID `2F8E6EED-68D5-4261-B8A3-12571BAA2DD4`
  matches the boot ADT root identity.
- Persistent store size 8590200832 bytes, including header and bitmap.
- Minimum userdata size 25421942784 bytes, including root, a 4 MiB guard,
  the store, and a 1 GiB tail reserve.

Full reports are `04-build/userdata-layout-audit.json`,
`04-build/userdata-sparse-verification.json`, and
`04-build/userdata-final-boot-inspection.json`.
Boot file inventories are recorded alongside each image.

## Device Status and Next Operation

Fastboot and ADB both returned empty device lists at the final check.
Device writes and new-image boot verification are pending device connection.
The device's current userdata size must be read before flashing.

The authorised deployment overwrites userdata and its Android user data.
Flash the validated sparse root image to userdata, then temporarily boot
the install-reset image once. After installation, use the normal image on
subsequent starts to preserve Data. Both boots must use this exact seed.
Existing GPT layout changes and reclamation of the old unixnu allocation
have not been performed in this task.

## Reproduction and Checks

`scripts/package-muyu-userdata.py` accepts the pinned lockscreen v3 template,
the fresh seed, its provenance JSON, and a new output directory. It packages
both normal and install-reset images while checking seed and APFS geometry.
`scripts/package-muyu-gm171-rebuild.py` also supports the new board storage
configuration and retains its historical unixnu/RAM mode.

`scripts/verify-userdata-root.py` streams the sparse file, checks physical
and decoded SHA-256 values, checks every manifest window, and identifies
the checksum-valid APFS volumes.

Verification completed successfully for six userdata regression tests,
the existing rebuild-packager smoke check, Python compilation, workflow
YAML/shell/embedded-Python syntax checks, and `git diff --check`.
