# Mu-Silicium integration patch

`muyu-unixnu-integration.patch` applies to the exact Mu-Silicium commit
`30cadfb43a8c2a234117a5503ca5b5c0058116c1`. It adds the UniXNU application,
boot-option registrar, FDT RAM disk driver and DarwinBoot loader to the muyu
DSC/FDF and places the drivers before DiskIo/FAT. It also adds the pinned
`v1.2.0-OneCrypto` `DEBUG/AARCH64` dual-copy provider through
`ONE_CRYPTO_PATH`, maps `SecurityStubDxe` to `DxeCryptLib`, and adds a null
capability-query shim to `RuntimeCryptLib`. DXE runtime drivers remain
statically linked to `RuntimeCryptLib`; no runtime verification API is spoofed.
The pinned `RuntimeCryptLib.inf` blob uses CRLF, so the workflow applies the
patch with whitespace-tolerant context matching and then verifies every
security-relevant entry and source file explicitly.

Verify and apply it with:

```sh
git -C Mu-Silicium apply --unidiff-zero --check patches/uefi/muyu-unixnu-integration.patch
git -C Mu-Silicium apply --unidiff-zero patches/uefi/muyu-unixnu-integration.patch
```

The workflow `.github/workflows/build-muyu-firmware.yml` performs this against
the pinned source, downloads and verifies `OneCrypto-Accelerated.zip`, builds
the FD and runs `scripts/verify-firmware-fd.py`.
