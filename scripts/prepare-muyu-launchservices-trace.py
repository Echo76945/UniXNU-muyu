#!/usr/bin/env python3
"""Build and verify a focused temporary trace image from a pinned Muyu baseline."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import tomllib


SCRIPTS = Path(__file__).resolve().parent
BOOT = 'muyu-m5-24A446-gop-v0.img'
EXPECTED = '6949935d73806c5f590e0b6f7af4d72aef00df7bdf4660cbc8f1da824ef26ce4'
FOCUS_LS = 'boot-ui-focus=lsd'
FOCUS_UI = 'muyu-logo-ui-history=1'
ISOLATE_LIVE_ACTIVITIES = 'sheng-disable-jobs=com.apple.liveactivitiesd'
BUTTONS = 'muyu-buttons=1'
TOUCH = 'muyu-touch-drv=1'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--expected-boot-sha256', default=EXPECTED,
                        help='Pin the boot SHA-256 of an independently verified diagnostic baseline')
    parser.add_argument('--check', action='store_true', help='Verify an existing candidate without modifying it')
    parser.add_argument('--ui-history', action='store_true', help='Sample backboardd and SpringBoard across startup')
    parser.add_argument('--isolate-liveactivities', action='store_true',
                        help='Disable only liveactivitiesd in the UI history entry')
    parser.add_argument('--buttons', action='store_true', help='Enable the verified two-key driver in the diagnostic entry')
    parser.add_argument('--touch', action='store_true', help='Enable the verified Novatek touch driver in the diagnostic entry')
    parser.add_argument('--no-home-button', action='store_true', help='Apply the Muyu buttons node to the diagnostic ADT')
    args = parser.parse_args()
    if args.isolate_liveactivities and not args.ui_history:
        parser.error('--isolate-liveactivities requires --ui-history')
    if args.buttons and not args.isolate_liveactivities:
        parser.error('--buttons requires --ui-history and --isolate-liveactivities')
    if args.touch and (args.buttons or not args.isolate_liveactivities):
        parser.error('--touch requires --isolate-liveactivities and cannot be combined with --buttons')
    if args.no_home_button and not args.touch:
        parser.error('--no-home-button requires --touch')
    baseline, output = args.baseline, args.output
    boot = (baseline / BOOT).read_bytes()
    if hashlib.sha256(boot).hexdigest() != args.expected_boot_sha256:
        raise SystemExit('The baseline does not match the observed diagnostic boot')
    display = runpy.run_path(str(SCRIPTS / 'prepare-muyu-display-v0.py'))
    fat_type = runpy.run_path(str(SCRIPTS / 'prepare-m5-entry-probe.py'))['Fat32']
    fat = fat_type(baseline / 'payload.img')
    original = bytes(fat.data)
    if args.buttons:
        bundled_kernel = fat.read_file(display['KERNEL'])
        report = json.loads((baseline / 'compose-report.json').read_bytes())
        if (report.get('muyu_buttons27') is not True or report.get('hid_deferred') is not False
                or report.get('sealed_kernel_sha256') != display['sha'](bundled_kernel)
                or b'muyu-buttons\0' not in bundled_kernel):
            raise SystemExit('The baseline lacks a verified 24A446 button kernel')
    if args.touch:
        bundled_kernel = fat.read_file(display['KERNEL'])
        report = json.loads((baseline / 'compose-report.json').read_bytes())
        from muyu_touch27_input import FIRMWARE_SHA256
        if (report.get('muyu_touch27', {}).get('firmware_sha256') != FIRMWARE_SHA256
                or report.get('sealed_kernel_sha256') != display['sha'](bundled_kernel)
                or b'muyu-touch-drv\0' not in bundled_kernel):
            raise SystemExit('The baseline lacks a verified 24A446 touch kernel')
    menu = display['CONFIG']
    raw = fat.read_file(menu)
    config = tomllib.loads(raw.decode())
    if config['boot'] != {'default': 'xnu-console', 'timeout': 0}:
        raise SystemExit('Unexpected default entry')
    entry, = [entry for entry in config['entry'] if entry['id'] == 'xnu-console']
    old = b'muyu-logo-status=1"'
    if raw.count(old) != 1 or b'boot-ui-focus' in raw or b'muyu-logo-ui-history' in raw:
        raise SystemExit('Unexpected diagnostic arguments')
    focus = FOCUS_UI if args.ui_history else FOCUS_LS
    if args.isolate_liveactivities:
        if b'sheng-disable-jobs=' in raw:
            raise SystemExit('The baseline already has a custom job override')
        focus += ' ' + ISOLATE_LIVE_ACTIVITIES
    if args.buttons or args.touch:
        if b'muyu-buttons' in raw or b'muyu-touch-drv' in raw:
            raise SystemExit('The baseline already enables or configures an input experiment')
        focus += ' ' + (TOUCH if args.touch else BUTTONS)
        # Preserve the menu ID and timeout; only label the experimental entry.
        old_title = ('title = "' + entry['title'] + '"').encode()
        if raw.count(old_title) != 1:
            raise SystemExit('The diagnostic menu title is not unique')
        entry['title'] = ('Muyu 24A446 Novatek touch test' if args.touch
                          else 'Muyu 24A446 input diagnostics (Power / Vol Down)')
    entry['args'] += ' ' + focus
    modified = raw.replace(old, old[:-1] + b' ' + focus.encode() + b'"')
    if args.buttons or args.touch:
        modified = modified.replace(old_title, ('title = "' + entry['title'] + '"').encode())
    if tomllib.loads(modified.decode()) != config or len(entry['args'].encode()) > 1000:
        raise SystemExit('Unreviewed menu or command-line length change')
    fat.write_file(menu, modified)
    adt_path = display['KERNEL'] + '.adt'
    if args.no_home_button:
        original_adt = fat.read_file(adt_path)
        updated_adt = display['with_no_home_button'](original_adt)
        fat.write_file(adt_path, updated_adt)
    payload = output / 'payload.img'
    if args.check:
        with tempfile.TemporaryDirectory(prefix='muyu-lsd-check-') as stage:
            report = display['compose'](boot, original, fat.data, Path(stage) / BOOT)
        if hashlib.sha256((output / BOOT).read_bytes()).hexdigest() != report['boot_sha256']:
            raise SystemExit('Boot image does not match the verified comparison')
    else:
        output.mkdir(exist_ok=False)
        payload.write_bytes(fat.data)
        report = display['compose'](boot, original, fat.data, output / BOOT)
    readback = fat_type(payload)
    if readback.read_file(menu) != modified:
        raise SystemExit('Incorrect focus argument readback')
    readback.write_file(menu, raw)
    if args.no_home_button:
        if readback.read_file(adt_path) != updated_adt:
            raise SystemExit('Incorrect buttons node readback')
        readback.write_file(adt_path, original_adt)
    if readback.data != original:
        raise SystemExit('Unexpected change to the diagnostic payload')
    verify_focus = '--logo-ui-history' if args.ui_history else '--launchservices-trace'
    verify_isolation = ['--isolate-liveactivities'] if args.isolate_liveactivities else []
    verify_input = ['--touch'] if args.touch else ['--buttons'] if args.buttons else []
    check = subprocess.run([sys.executable, '-X', 'utf8', str(SCRIPTS / 'verify-m5-adt.py'),
                            '--payload', str(payload), '--default-console', '--display-trace',
                            '--logo-status', verify_focus, *verify_isolation, *verify_input, '--vnode-budget'],
                           check=True, capture_output=True, timeout=60)
    verified = json.loads(check.stdout)
    if verified['status'] != 'pass' or verified['payload']['sha256'] != display['sha'](fat.data):
        raise SystemExit('Payload verification failed')
    report.update(status='offline-pass', baseline_boot_sha256=args.expected_boot_sha256, payload_sha256=verified['payload']['sha256'],
                  console_arg=focus, default_entry='xnu-console', console_kernel_args_bytes=len(entry['args'].encode()))
    if args.no_home_button:
        report.update(home_button_type=2, adt_sha256=display['sha'](updated_adt))
    if args.check:
        if (json.loads((output / 'comparison.json').read_bytes()) != report or
                json.loads((output / 'verify-adt.json').read_bytes()) != verified):
            raise SystemExit('Saved verification records differ from readback')
    else:
        (output / 'verify-adt.json').write_bytes(check.stdout)
        (output / 'comparison.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
