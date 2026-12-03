# Mu-Silicium integration patch

`muyu-unixnu-integration.patch` applies to the exact Mu-Silicium commit
`30cadfb43a8c2a234117a5503ca5b5c0058116c1`. It adds the UniXNU application,
boot-option registrar, FDT RAM disk driver and DarwinBoot loader to the muyu
DSC/FDF and places the drivers before DiskIo/FAT. It also adds the pinned
`v1.2.0-OneCrypto` `DEBUG/AARCH64` dual-copy provider from the workspace-relative
staging directories `muyuPkg/OneCryptoBin` and `muyuPkg/OneCryptoLoaders`.
It maps `SecurityStubDxe` to `DxeCryptLib`. DXE runtime drivers remain
statically linked to `RuntimeCryptLib`, which gains two real compatibility
paths:

- `X509IsPublicKeySupported()` parses the X.509 key and runs OpenSSL's
  `EVP_DigestVerifyInit()` plus `EVP_PKEY_public_check()` before reporting it
  usable.
- `CmsGetSignerInfoNum()` uses the existing `WrapPkcs7Data()` and PKCS#7 parser
  to count the actual `SignerInfo` entries.

The optional `GetCryptoOpCapability()` ECIT query remains a null reporting shim;
runtime variable verification does not use it, and no runtime verification API
is replaced by an empty success or spoofed result.

The downloaded package must be copied into the Mu-Silicium workspace after the
patch is applied. EDK2 must not see `ONE_CRYPTO_PATH`: that variable is only a
temporary CI download location. The pinned `RuntimeCryptLib.inf` blob uses CRLF,
so apply the patch with whitespace-tolerant context matching, then verify every
security-relevant entry and staged source file explicitly.

Verify and apply it with:

```sh
test -z "$(git -C Mu-Silicium status --porcelain)"
patch="$PWD/patches/uefi/muyu-unixnu-integration.patch"
git -C Mu-Silicium apply --ignore-space-change --unidiff-zero --check \
  "$patch"
git -C Mu-Silicium apply --ignore-space-change --unidiff-zero \
  "$patch"

one_crypto=path/to/OneCrypto-Accelerated/DEBUG/AARCH64
stage=Mu-Silicium/Platforms/Xiaomi/muyuPkg
mkdir -p "$stage/OneCryptoBin" "$stage/OneCryptoLoaders"
for file in \
  OneCryptoBin/OneCryptoBinDxe.efi \
  OneCryptoBin/OneCryptoBinDxe.depex \
  OneCryptoBin/OneCryptoBinDxe.inf \
  OneCryptoLoaders/OneCryptoLoaderDxe.efi \
  OneCryptoLoaders/OneCryptoLoaderDxe.depex \
  OneCryptoLoaders/OneCryptoLoaderDxe.inf; do
  install -D -m 0644 "$one_crypto/$file" "$stage/$file"
done
```

The workflow `.github/workflows/build-muyu-firmware.yml` performs this against
the pinned source, downloads and verifies `OneCrypto-Accelerated.zip`, stages
the six required files inside `muyuPkg`, verifies the runtime compatibility
calls are present in the built source, builds the FD and runs
`scripts/verify-firmware-fd.py`.

`muyu-unixnu-bootimg-existing-dtb.patch` applies to pinned UniXNU
`5fb27f3eece0512210eecfea18c551600db8e5b3`. It makes `bootimg` update DTB
properties when the supplied Mu-Silicium DTB already contains the target node,
instead of failing an unconditional `fdtput -c` create.

`muyu-unixnu-handoff-probe.patch` applies after the bootimg compatibility patch
to the same UniXNU pin. It paints four cumulative handoff blocks along the top
edge:

1. `UniXNUApplicationEntry()` started;
2. `UniXNUBootEntry()` was called;
3. the DarwinBoot loader protocol was located;
4. immediately before `Loader->Boot()`.

It also paints five cumulative payload blocks along the bottom edge:

1. SEC entry-argument HOB present and readable;
2. firmware FDT header valid;
3. non-empty `/chosen` initrd range;
4. a BlockIo handle with the UniXNU RAM-disk vendor device path was matched;
5. `HandleProtocol(SimpleFileSystem)` succeeded on that exact BlockIo handle.

The payload probe logs the BlockIo enumeration status and count, matched handle,
and same-handle SFS status. On failure, its menu footer shows the parent
medium's last block (`L=`, hex), the runtime FDT initrd start+length (`i`,
hex), and three values from sector zero (`f`): bytes per sector (decimal),
total sectors (hex), and the little-endian boot signature (hex). Only
interpret the sector fields if the parent DiskIo read succeeded (`d0r0`).
For the 94 MiB FAT candidate, expect `L=2EFFF` and `f512/2F000/AA55`.
A relocated initrd start alone is not a mismatch. The first incomplete stage is
red, so no matching BlockIo handle is distinguishable from a matched handle
without SFS.

A third row of ten blocks sits immediately below the top handoff row and tracks
the actual configuration read path:

1. configuration loading started;
2. SimpleFileSystem handles enumerated;
3. payload RAM disk SimpleFileSystem handle identified by vendor GUID
   `A9C6827C-1BD8-410C-885A-C46500F7D836`;
4. `HandleProtocol(SimpleFileSystem)` succeeded;
5. `OpenVolume()` succeeded;
6. `Root->Open(unixnu.toml)` succeeded;
7. `GetInfo()` returned usable metadata;
8. `Read()` returned file contents;
9. the TOML parser accepted the file;
10. at least one boot entry was discovered.

Passed stages are green, the failing stage is red, and untouched stages are
dark gray. The configuration row is repainted after the menu action is chosen,
so the result remains visible after the UI has finished drawing. A failed RAM
disk read also puts its exact `EFI_STATUS` on the menu footer.

These blocks are deliberately separate from DarwinBoot's bottom-edge stages
1-4 and its full-width `DarwinEnter` bar. The workflow applies the patch,
verifies call order and milestone coverage, includes the new source in the
captured diff and records the verification report in the firmware artifact.

`muyu-bds-direct-unixnu-start.patch` applies to the pinned Mu-Silicium
BootManagerLib after the integration patch. The most recent physical-device
run displayed `UniXNUDxe.efi` in the driver map but no stage-1 handoff block,
which means the application entry was not reached before BDS selected Android.
The patch starts UniXNU directly at the end of
`PlatformBootManagerAfterConsole()` by reading `UniXNU.efi`'s PE32 section with
`GetSectionFromAnyFv()` and passing that buffer to `LoadImage()` and
`StartImage()`. This avoids relying on the registrar's late `BootOrder` update
or on a device path built from BDS's loaded-image handle. The verifier checks
the load/start order and records both source hashes in the firmware artifact.

`muyu-sec-entry-arg.patch` applies after the integration patch to the pinned
Mu-Silicium SEC. Upstream SEC starts a new call chain by overwriting x0, so the
device-tree pointer supplied by the bootloader never reaches DXE.
`UniXNURamDiskDxe` consequently reports `no entry argument HOB`, the payload
FAT volume never appears, and the UniXNU menu falls back to its built-in
configuration with `no boot entry found`.

The patch saves x0 in the AArch64 callee-saved x19 register across platform
assembly initialization, passes it into `SecEntry`, and publishes it as a
`UINT64` in HOB `DAEE82E6-8090-4E72-BFB9-78C13CD4E359` after SEC memory
initialization. The workflow applies and verifies the source handoff, while
`verify-firmware-fd.py` requires the unique `UNIXNUSEC: entry argument` marker
and GUID in the uncompressed outer `FVMAIN_COMPACT` volume so a firmware built
without the producer cannot pass. The inner LZMA-expanded FVMAIN remains
responsible for the DXE consumer modules.

`muyu-darwinboot-stage-probe.patch` applies to pinned DarwinBoot
`5243c68ec332a227fe3680cd5da6d5a0e127035c`, which UniXNU
`5fb27f3eece0512210eecfea18c551600db8e5b3` records. It adds four persistent
GOP blocks along the bottom edge:

1. kernel read and parsed;
2. device tree and sidecars validated;
3. memory window populated;
4. final memory map prepared before `ExitBootServices`.

Four dark-gray blocks are painted after GOP acquisition and before the kernel
read; no blocks therefore means DarwinBoot's pre-kernel path was not reached.
Reached blocks turn green. The existing top green bar remains the separate
`DarwinEnter` marker. The workflow initializes this exact submodule, applies the
patch, verifies checkpoint order, and retains the submodule diff and source
hash in the firmware artifact.
