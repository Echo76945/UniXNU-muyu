# M5 preparation: obtain kernel and payload

M5 asks for the XNU kernel to load and execute on the device. The current
workspace has no archived `kernel.macho` or `payload.img`: the earlier successful
M1-M3 run published only redacted text logs, so the Apple-derived binaries ended
with that runner session.

The branch now restores the muyu Data seed workflow and adds an optional
encrypted output export to `muyu-macos.yml`.

## Build sequence

1. Run **Muyu Data seed candidate** on branch `muyu-ipados27` with:
   - mode: `generate`
   - launchd SHA-256:
     `c640246d38aaeb2d2372aff1e5aa0de59dec267f53c0dfc155f7837e717af68b`
   - grow GiB: `200`
   - skip setup: `true`
2. The generated run is `46439426378`, source SHA
   `4da226e78b317e89f8b60793bd1c52a7851c39e8`, packed SHA-256
   `258aa0382637b950b18116c0d7a96b0f40182c645f787a9b948bf20b00ceab80`.
   Its encrypted artifact expires 2026-12-01 14:37 UTC / 22:37 local.
3. Run **Muyu macOS build** on branch `muyu-ipados27` with:
   - defconfig: `muyu-userland_defconfig`
   - steps: `kernel payload`
   - Xcode: `26.6`
   - runner: `macos-26-intel` if ARM runners stay queued
   - ipsw_url:
     `https://updates.cdn-apple.com/2026FallFCS/6074e110-d48d-40c2-b0e8-b611520941a3/iPad17,1,iPad17,2,iPad17,3,iPad17,4_27.0.1_24A446_Restore.ipsw`
   - data_seed_run_id: `46439426378`
   - data_seed_source_sha: `4da226e78b317e89f8b60793bd1c52a7851c39e8`
   - data_seed_packed_sha256:
     `258aa0382637b950b18116c0d7a96b0f40182c645f787a9b948bf20b00ceab80`
4. Download `muyu-m5-outputs-encrypted-<run-id>-<attempt>` within **24 hours**.

## Decrypt on Windows

Use the repository's existing `MUYU_DATA_SEED_PASSPHRASE` secret value locally;
do not put it in the repository. With OpenSSL available:

```powershell
openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -salt `
  -pass pass:'<the same passphrase>' `
  -in m5-outputs.tar.gz.enc `
  -out m5-outputs.tar.gz
tar -xzf m5-outputs.tar.gz
```

Then verify:

- `kernel/kernel.macho` against the new `kernel` verification hash.
- `payload/payload.img` against `payload.json`.
- `payload/payload.json` fields `kernel_sha256`, `payload_kernel_sha256`, and
  `adt_sha256`.

Do not boot the resulting payload until those offline checks pass and the user
explicitly authorizes the next device test.
