# Adreno740 local backports

`0001-bv-progress-hangcheck.patch` backports the hangcheck-relevant part of
Adreno740 commit `87371ec` ("fix(submit): count the BV thread's progress as
GPU progress") onto the accepted muyu baseline `22abfe4`.

Apply to a fresh worktree of `22abfe4` and pass it as the local Adreno740
module when building the kernel:

```sh
cd /Users/diannao/ipados27-muyu
git -C reference/NativeAdreno worktree add \
  reference/NativeAdreno-bvfix 22abfe46098e568fd0a66e1e358f021f2c0e964f
git -C reference/NativeAdreno-bvfix apply \
  "$PWD/reproduce/UniXNU-muyu-gpu/patches/adreno740/0001-bv-progress-hangcheck.patch"
cd reproduce/UniXNU
./unixnu build -D ../UniXNU-muyu-gpu \
  --local-module driver:Adreno740=/Users/diannao/ipados27-muyu/reference/NativeAdreno-bvfix \
  ... kernel
```

This patch by itself did not make the clean configuration succeed
(gm45), and with the diag pair it is being tested as gm46.
