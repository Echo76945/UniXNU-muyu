# Mu-Silicium integration patch

`muyu-unixnu-integration.patch` applies to the exact Mu-Silicium commit
`30cadfb43a8c2a234117a5503ca5b5c0058116c1`. It adds the UniXNU application,
boot-option registrar, FDT RAM disk driver and DarwinBoot loader to the muyu
DSC/FDF and places the drivers before DiskIo/FAT.

The patch is zero-context by design. Verify and apply it with:

```sh
git -C Mu-Silicium apply --unidiff-zero --check patches/uefi/muyu-unixnu-integration.patch
git -C Mu-Silicium apply --unidiff-zero patches/uefi/muyu-unixnu-integration.patch
```

The workflow `.github/workflows/build-muyu-firmware.yml` performs this against
the pinned source, builds the FD and runs `scripts/verify-firmware-fd.py`.
