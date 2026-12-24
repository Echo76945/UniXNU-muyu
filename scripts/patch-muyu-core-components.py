#!/usr/bin/env python3
"""Restore the SM7675 kit declaration required by the pinned package134 board."""

import argparse
from pathlib import Path
import tomllib


ENTRY = """[[component]]
id = "Sm7675Platform"
kind = "kit"
function = "SM7675 GMU and GPU SMMU platform operations"
scope = "soc"
path = "kits/Sm7675Platform"
hardware = ["SM7675", "gen7_11_0"]
os_abi = []
board_dependencies = ["firmware", "power votes"]
verified_devices = []
dependencies = []
source_files = []
runtime_identifiers = []
build_stage = "embedded"
build = []
outputs = []
"""


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("catalog", type=Path)
args = parser.parse_args()

source = args.catalog.read_text(encoding="utf-8")
components = tomllib.loads(source).get("component", [])
existing = [entry for entry in components if entry.get("id") == "Sm7675Platform"]
if existing:
    required = {
        "kind": "kit",
        "path": "kits/Sm7675Platform",
        "build_stage": "embedded",
        "dependencies": [],
    }
    if len(existing) != 1 or any(existing[0].get(key) != value for key, value in required.items()):
        raise SystemExit("Pinned SM7675 component declaration changed")
    print("SM7675 component declaration already present")
else:
    separator = "\n" if source.endswith("\n") else "\n\n"
    args.catalog.write_text(source + separator + ENTRY, encoding="utf-8")
    repaired = tomllib.loads(args.catalog.read_text(encoding="utf-8")).get("component", [])
    matches = [entry for entry in repaired if entry.get("id") == "Sm7675Platform"]
    if len(matches) != 1 or matches[0].get("path") != "kits/Sm7675Platform":
        raise SystemExit("SM7675 component declaration did not validate")
    print("SM7675 component declaration restored for package134")
