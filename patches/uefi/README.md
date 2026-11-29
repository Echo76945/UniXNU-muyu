# Mu-Silicium integration patch

`muyu-unixnu-integration.patch` applies to the exact Mu-Silicium commit
`30cadfb43a8c2a234117a5503ca5b5c0058116c1`. It adds the UniXNU application,
boot-option registrar, FDT RAM disk driver and DarwinBoot loader to the muyu
DSC/FDF and places the drivers before DiskIo/FAT. It also adds the pinned
`v1.2.0-OneCrypto` `DEBUG/AARCH64` dual-copy provider from the workspace-relative
staging directories `muyuPkg/OneCryptoBin` and `muyuPkg/OneCryptoLoaders`.
It maps `SecurityStubDxe` to `DxeCryptLib` and adds a null capability-query shim
to `RuntimeCryptLib`. DXE runtime drivers remain statically linked to
`RuntimeCryptLib`; no runtime verification API is spoofed.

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
the six required files inside `muyuPkg`, builds the FD and runs
`scripts/verify-firmware-fd.py`.
