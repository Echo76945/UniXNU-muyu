#!/usr/bin/env python3
"""Exercise DarwinBoot's staged-fileset checks on fixtures and optional build outputs."""

import argparse
import os
from pathlib import Path
import subprocess
import tempfile


PREAMBLE = r'''
#include <assert.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint64_t UINT64;
typedef uint32_t UINT32;
typedef uint8_t UINT8;
typedef size_t UINTN;
typedef int EFI_STATUS;
typedef int BOOLEAN;
#define STATIC static
#define CONST const
#define TRUE 1
#define FALSE 0
#define EFI_SUCCESS 0
#define EFI_LOAD_ERROR 1
#define EFI_CRC_ERROR 2
#define EFI_UNSUPPORTED 3
#define EFI_ERROR(status) ((status) != EFI_SUCCESS)
#define MAX_UINT64 UINT64_MAX
#define WINDOW_SIZE UINT64_C(0x10000000)
#define SIZE_2MB UINT64_C(0x200000)
#define EFI_PAGE_MASK 4095
#define MAX_SEGMENTS 64
#define MIN(a, b) ((a) < (b) ? (a) : (b))
#define MAX(a, b) ((a) > (b) ? (a) : (b))
#define CompareMem memcmp
#define ZeroMem(p, n) memset(p, 0, n)
static UINT32 U32(const void *p) { UINT32 v; memcpy(&v, p, 4); return v; }
static UINT64 U64(const void *p) { UINT64 v; memcpy(&v, p, 8); return v; }
static void put32(void *p, UINT32 v) { memcpy(p, &v, 4); }
'''

TEST = r'''
static void check(const UINT8 *file, UINT8 *ram, const KERNEL *k, EFI_STATUS want, UINT32 count) {
    UINT32 observed = UINT32_MAX;
    assert(VerifyStagedFileset(file, k, (UINT64)(UINTN)ram, &observed) == want);
    assert(observed == count);
}

static void check_fixture(void) {
    enum { PAGE = 4096 };
    UINT8 file[3 * PAGE] = {0};
    UINT8 ram[sizeof(file)] = {0};
    KERNEL k = {0};
    k.Base = UINT64_C(0xfffffff007004000);
    k.Count = 3;
    k.Segments[0] = (SEGMENT){k.Base, PAGE, 0, PAGE, 5};
    k.Segments[1] = (SEGMENT){k.Base + 2 * PAGE, PAGE, PAGE, PAGE, 1};
    k.Segments[2] = (SEGMENT){k.Base + PAGE, PAGE, 2 * PAGE, PAGE, 3};
    // The fileset describes a chained-fixup blob in the second file segment,
    // mapped as the third page. The second RAM page deliberately stays zero.
    put32(file + 12, 12);
    put32(file + 20, 16);
    put32(file + 32, UINT32_C(0x80000034));
    put32(file + 36, 16);
    put32(file + 40, PAGE + 128);
    put32(file + 44, 80);
    put32(file + PAGE + 132, 28);
    put32(file + PAGE + 156, 10);
    memcpy(ram, file, PAGE);
    memcpy(ram + 2 * PAGE, file + PAGE, PAGE);
    check(file, ram, &k, EFI_SUCCESS, 10);

    // Corruption can affect the count or any other file-backed segment.
    ram[2 * PAGE + 156] ^= 0x0a;
    check(file, ram, &k, EFI_CRC_ERROR, 0);
    ram[2 * PAGE + 156] ^= 0x0a;
    ram[PAGE + 100] = 1;
    check(file, ram, &k, EFI_CRC_ERROR, 0);
    ram[PAGE + 100] = 0;

    // An identical staged copy is still rejected if the starts table is
    // missing, truncated, or outside this segment.
    put32(file + PAGE + 156, 0);
    put32(ram + 2 * PAGE + 156, 0);
    check(file, ram, &k, EFI_LOAD_ERROR, 0);
    put32(file + PAGE + 156, 13);
    put32(ram + 2 * PAGE + 156, 13);
    check(file, ram, &k, EFI_LOAD_ERROR, 0);
    put32(file + PAGE + 132, 77);
    put32(ram + 2 * PAGE + 132, 77);
    check(file, ram, &k, EFI_LOAD_ERROR, 0);
    put32(file + 40, 2 * PAGE - 30);
    put32(ram + 40, 2 * PAGE - 30);
    check(file, ram, &k, EFI_LOAD_ERROR, 0);

    put32(file + 12, 2);
    check(file, ram, &k, EFI_SUCCESS, 0);
    puts("PASS: staged bytes, reordered fixups, corruption, and bounded starts table");
}

static int check_collection(const char *path) {
    FILE *file = fopen(path, "rb");
    if (!file) { perror(path); return 1; }
    UINT8 *image = NULL, *ram = NULL;
    int failed = 1;
    KERNEL k;
    UINT32 chains = 0;
    const char *stage = "read";
    if (fseek(file, 0, SEEK_END)) goto done;
    const long length = ftell(file);
    if (length < 32 || (UINT64)length > WINDOW_SIZE || fseek(file, 0, SEEK_SET)) goto done;
    image = malloc((UINTN)length);
    if (!image || fread(image, 1, (UINTN)length, file) != (UINTN)length) goto done;

    stage = "parse";
    if (U32(image + 12) != 12 || ParseKernel(image, (UINTN)length, &k) != EFI_SUCCESS) goto done;
    stage = "stage";
    const UINTN span = (UINTN)(k.End - k.Base);
    ram = calloc(1, span);
    if (!ram) goto done;
    for (UINTN i = 0; i < k.Count; ++i) {
        const SEGMENT *s = &k.Segments[i];
        if (s->FileSize) memcpy(ram + (s->Address - k.Base), image + s->FileOffset, (UINTN)s->FileSize);
    }
    stage = "readback";
    if (VerifyStagedFileset(image, &k, (UINT64)(UINTN)ram, &chains) != EFI_SUCCESS) goto done;
    printf("PASS: %s: image_bytes=%ld span_bytes=%zu segments=%zu chain_segments=%u\n",
           path, length, span, k.Count, (unsigned)chains);
    failed = 0;
done:
    if (failed) fprintf(stderr, "FAIL: %s: %s\n", path, stage);
    free(ram);
    free(image);
    fclose(file);
    return failed;
}

int main(int argc, char **argv) {
    check_fixture();
    for (int i = 1; i < argc; ++i) {
        if (check_collection(argv[i])) return 1;
    }
    return 0;
}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('darwinboot', type=Path)
    parser.add_argument('kernels', type=Path, nargs='*', help='Packaged Mach-O filesets to stage in host RAM')
    parser.add_argument('--cc', default='clang')
    parser.add_argument('--cc-arg', action='append', default=[], help='Extra compiler front-end argument, e.g. cc for Zig')
    args = parser.parse_args()
    source = (args.darwinboot / 'DarwinBootPkg/Driver/DarwinBoot.c').read_text(encoding='utf-8')
    types = source[source.index('typedef struct {'):source.index('STATIC EFI_HANDLE')]
    check = source[source.index('STATIC\nEFI_STATUS\nParseKernelHeader'):
                   source.index('STATIC\nBOOLEAN\nAdtNode')]
    with tempfile.TemporaryDirectory(prefix='muyu-staged-fileset-') as name:
        root = Path(name)
        test = root / 'staged-fileset.c'
        exe = root / ('staged-fileset.exe' if os.name == 'nt' else 'staged-fileset')
        test.write_text(PREAMBLE + types + check + TEST, encoding='utf-8')
        subprocess.run([args.cc, *args.cc_arg, '-std=c11', '-Wall', '-Wextra', '-Werror',
                        str(test), '-o', str(exe)], check=True)
        subprocess.run([str(exe), *(str(path) for path in args.kernels)], check=True)


if __name__ == '__main__':
    main()
