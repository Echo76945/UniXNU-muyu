#!/usr/bin/env python3
"""Run one XNU bootstrap pass and verify the records needed by driver builders."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", required=True, type=Path)
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    return parser.parse_args()


def main():
    args = parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.path.insert(0, str(Path.cwd() / "scripts"))

    from unixnu import feeds, kernel, patches
    from unixnu.cli import parser as cli_parser
    from unixnu.config import Context

    ctx = Context(
        cli_parser().parse_args(
            ["build", "kernel", "--skip-prelink", "-D", str(args.device)]
        )
    )
    modules = feeds.resolve(ctx)
    env = dict(os.environ, ZERO_AR_DATE="1")
    env.update(kernel.xnu_env(ctx))
    env.update(kernel.version_env(modules, ctx))
    env.update(JOBS=str(ctx.jobs), XNU_BOOTSTRAP="1", XNU_BOOT_PROGRESS="0")
    if ctx.schema_version == 2:
        env["UNIXNU_PATCH_LIST"] = str(patches.prepare(ctx, modules, env=env))
        generated = ctx.tree / "build/generated"
        generated.mkdir(parents=True, exist_ok=True)
        env["UNIXNU_GENERATED_DIR"] = str(generated)

    work = ctx.work
    script = ctx.tree / "scripts/build-xnu-4k-baseline.sh"
    args.log.parent.mkdir(parents=True, exist_ok=True)
    with args.log.open("w", encoding="utf-8", errors="replace") as log:
        process = subprocess.Popen(
            ["bash", str(script)],
            cwd=ctx.tree,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert process.stdout is not None
        for line in process.stdout:
            sys.stdout.write(line)
            log.write(line)
        initial_exit_code = process.wait()

    record = (
        work
        / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT/startup.o.json"
    )
    framework = (
        work
        / ".cache/fakeroot/System/Library/Frameworks/Kernel.framework/Versions/A"
    )
    headers = [
        framework / directory / "kern/clock.h"
        for directory in ("Headers", "PrivateHeaders")
    ]
    config = (work / ".config").read_text(encoding="utf-8")
    required_config = (
        "CONFIG_XNU_SOURCE_CORECRYPTO14=y",
        "CONFIG_XNU_ARM_DT_PLATFORM=y",
        "CONFIG_XNU_ARMCPU=y",
        "CONFIG_XNU_NATIVE_ARCH_TIMER=y",
        "CONFIG_XNU_NATIVE_PAN=y",
        'CONFIG_XNU_CRYPTO_BOOTSTRAP="source"',
    )
    missing_config = [
        line for line in required_config if line not in config.splitlines()
    ]
    if missing_config:
        raise SystemExit("audit config is missing: " + ", ".join(missing_config))
    if not record.is_file():
        raise SystemExit(
            f"bootstrap did not leave the required compile record: {record}"
        )
    if not any(path.is_file() for path in headers):
        raise SystemExit("bootstrap did not leave Kernel.framework headers")

    report = {
        "initial_exit_code": initial_exit_code,
        "compile_record": str(record),
        "kernel_headers": [str(path) for path in headers if path.is_file()],
        "expected_initial_stop": True,
        "reason": "The one-pass bootstrap has no source crypto or platform archives yet.",
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
