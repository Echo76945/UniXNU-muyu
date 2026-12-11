#!/usr/bin/env python3
"""Isolate the screen status worker on the working 24A446 Tianma candidate."""
import argparse
import json
from pathlib import Path
import runpy
import tomllib


SCRIPTS = Path(__file__).resolve().parent
BOOT = 'muyu-m5-24A446-gop-v0.img'
TIANMA_BOOT = '10be2843c3664b10c6900a0d34bbd6926168de5fb72d56d7761b6d4a5607f3e5'
STATUS_ARG = 'muyu-logo-status=1'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    display = runpy.run_path(str(SCRIPTS / 'prepare-muyu-display-v0.py'))
    fat_type = runpy.run_path(str(SCRIPTS / 'prepare-m5-entry-probe.py'))['Fat32']
    sha = display['sha']
    boot = (args.baseline / BOOT).read_bytes()
    if sha(boot) != TIANMA_BOOT:
        raise ValueError('Unexpected Tianma baseline boot')
    fat = fat_type(args.baseline / 'payload.img')
    original = bytes(fat.data)
    config = display['CONFIG']
    menu = fat.read_file(config)
    expected = tomllib.loads(menu.decode())
    console, = [item for item in expected['entry'] if item['id'] == expected['boot']['default']]
    option = (' ' + STATUS_ARG).encode()
    flags = console['args'].split()
    if (console['id'] != 'xnu-console' or flags.count(STATUS_ARG) != 1
            or 'muyu-touch-drv=1' not in flags or 'muyu-display-trace=1' not in flags
            or menu.count(option + b' ') != 1):
        raise ValueError('Unexpected Tianma console entry')
    console['args'] = console['args'].replace(' ' + STATUS_ARG + ' ', ' ', 1)
    updated = menu.replace(option + b' ', b' ', 1)
    if tomllib.loads(updated.decode()) != expected:
        raise ValueError('The menu change is not limited to the screen status argument')

    fat.write_file(config, updated)
    payload = bytes(fat.data)
    args.output.mkdir()
    payload_path = args.output / 'payload.img'
    payload_path.write_bytes(payload)
    checked = fat_type(payload_path)
    if checked.read_file(config) != updated:
        raise ValueError('The menu did not round-trip')
    checked.write_file(config, menu)
    if checked.data != original:
        raise ValueError('Payload changed outside the menu')
    report = display['compose'](boot, original, payload, args.output / BOOT)
    report.update(baseline_boot_sha256=TIANMA_BOOT, payload_sha256=sha(payload),
                  kernel_sha256=sha(fat.read_file(display['KERNEL'])), removed_argument=STATUS_ARG)
    text = json.dumps(report, indent=2) + '\n'
    (args.output / 'comparison.json').write_text(text, encoding='utf-8')
    print(text, end='')


if __name__ == '__main__':
    main()
