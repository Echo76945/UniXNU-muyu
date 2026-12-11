#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-2-Clause-Patent
set -euo pipefail

work=$(mktemp -d "$RUNNER_TEMP/muyu-logo-tools.XXXXXX")
bin="$work/bin"
mkdir "$bin"

# Exercise the same two Mach-O transformations as the display and storage
# archive builders, not just the tool's --version implementation.
printf '%s\n' '.text' '__GLOBAL__sub_I_muyu_probe:' '  ret' \
  '.section __DATA,__mod_init_func,mod_init_funcs' \
  '  .quad __GLOBAL__sub_I_muyu_probe' > "$work/probe.s"
xcrun --sdk iphoneos clang -target arm64e-apple-ios27.0 \
  -c "$work/probe.s" -o "$work/probe.o"
input_headers=$(xcrun otool -l "$work/probe.o")
[[ "$input_headers" == *'sectname __mod_init_func'* ]]

probe_objcopy() {
  local candidate=$1 headers symbols
  [[ "$candidate" == /* && -x "$candidate" ]] || return 1
  printf 'Checking Mach-O objcopy: %s\n' "$candidate"
  "$candidate" --remove-section=__DATA,__mod_init_func \
    --globalize-symbol=__GLOBAL__sub_I_muyu_probe \
    "$work/probe.o" "$work/stripped.o" || return 1
  headers=$(xcrun otool -l "$work/stripped.o") || return 1
  symbols=$(xcrun nm -gU "$work/stripped.o") || return 1
  [[ "$headers" != *'sectname __mod_init_func'* &&
     "$symbols" == *' T __GLOBAL__sub_I_muyu_probe'* ]]
}

storage_objcopy() {
  # Resolve exactly as the pinned UniXNU archive builder does, including its
  # Homebrew PATH prefix. The shim cannot shadow tools in that prefix.
  PATH="$bin:$PATH" PYTHONPATH="$PWD/scripts" python3 -c '
import os
from unixnu.kernel import toolchain_path
from unixnu.util import tool
os.environ["PATH"] = toolchain_path()
print(tool("llvm-objcopy"))
' 2>/dev/null
}

select_objcopy() {
  local candidate prefix
  candidate=$(storage_objcopy || true)
  if probe_objcopy "$candidate"; then
    objcopy="$candidate"
    return 0
  fi
  candidate=$(xcrun --find llvm-objcopy 2>/dev/null || true)
  if probe_objcopy "$candidate"; then
    objcopy="$candidate"
    return 0
  fi
  prefix=$(brew --prefix)
  for candidate in "$prefix"/opt/llvm@*/bin/llvm-objcopy; do
    if probe_objcopy "$candidate"; then
      objcopy="$candidate"
      return 0
    fi
  done
  return 1
}

if ! select_objcopy; then
  echo 'No compatible preinstalled LLVM objcopy; installing the LLVM bottle'
  brew install --force-bottle llvm
  select_objcopy || { echo '::error::No LLVM objcopy passed the Mach-O probe'; exit 1; }
fi

ln -s "$objcopy" "$bin/llvm-objcopy"
resolved=$(storage_objcopy)
if [ ! "$resolved" -ef "$objcopy" ]; then
  echo "::error::Storage would use $resolved instead of the validated $objcopy"
  exit 1
fi

if ! command -v unifdef >/dev/null; then
  unifdef=$(xcrun --find unifdef 2>/dev/null || true)
  if [ ! -x "$unifdef" ]; then
    brew install --force-bottle unifdef
    unifdef="$(brew --prefix unifdef)/bin/unifdef"
  fi
  test -x "$unifdef"
  ln -s "$unifdef" "$bin/unifdef"
fi

printf 'Validated llvm-objcopy: %s\n' "$objcopy"
printf 'MUYU_LLVM_OBJCOPY=%s\n' "$objcopy" >> "$GITHUB_ENV"
printf '%s\n' "$bin" >> "$GITHUB_PATH"
