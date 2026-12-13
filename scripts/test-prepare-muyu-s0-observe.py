#!/usr/bin/env python3
import hashlib
import json
from pathlib import Path
import runpy
import tempfile
import tomllib
import unittest


module = runpy.run_path(str(Path(__file__).with_name('prepare-muyu-s0-observe.py')))
control = runpy.run_path(str(Path(__file__).with_name('prepare-muyu-s0-disabled.py')))
FLAGS = ('sheng-smp=0 armcpu-spi-ipi=0 sheng-data-persist=0 sheng-log=0 native-ufs-root=1 '
         'native-ufs-allow-unverified=0 muyu-root-partition=unixnu')
CONSOLE = FLAGS + ' muyu-panic-console=1 muyu-touch-drv=1 muyu-touch-latency=1'


def menu(console=CONSOLE, normal=FLAGS, default='xnu-console', initrd='Payloads/scratch-data.img'):
    entries = ''.join(
        f'[[entry]]\nid = "{entry_id}"\ntype = "xnu"\npath = "Payloads/kernel.macho"\n'
        f'initrd = "{initrd}"\nargs = "{flags}"\n'
        for entry_id, flags in (('xnu', normal), ('xnu-console', console)))
    return f'[boot]\ndefault = "{default}"\ntimeout = 0\n\n{entries}'.encode()


class S0MenuTests(unittest.TestCase):
    def test_only_default_args_change(self):
        original = menu()
        updated, flags = module['s0_menu'](original)
        arg = module['ARG']
        self.assertEqual(flags, f'{CONSOLE} {arg}')
        expected = tomllib.loads(original.decode())
        expected['entry'][1]['args'] = flags
        self.assertEqual(tomllib.loads(updated.decode()), expected)
        self.assertEqual(updated.replace(f' {arg}"'.encode(), b'"'), original)

    def test_rejects_other_default_or_seed(self):
        for raw in (menu(default='xnu'), menu(initrd='Payloads/alternate-seed.img')):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                module['s0_menu'](raw)

    def test_rejects_cpu_or_diagnostic_changes_in_any_xnu_entry(self):
        switches = ('smp=1', 'armcpu-self-ipi=1', 'armcpu-diagnostics=1',
                    'muyu-logo-status=1', module['ARG'], 'armcpu-spi-ipi=1')
        for switch in switches:
            for raw in (menu(console=f'{CONSOLE} {switch}'), menu(normal=f'{FLAGS} {switch}')):
                with self.subTest(switch=switch), self.assertRaises(ValueError):
                    module['s0_menu'](raw)

    def test_rejects_truncated_boot_arguments(self):
        with self.assertRaisesRegex(ValueError, '1000-byte'):
            module['s0_menu'](menu(console=f'{CONSOLE} x={"a" * 1000}'))


class S0DisabledControlTests(unittest.TestCase):
    def test_disables_probe_in_only_the_default_entry(self):
        enabled, _ = module['s0_menu'](menu())
        disabled, offset = control['disabled_menu'](enabled)
        control['require_only_flag_change'](enabled, disabled, offset)
        expected = tomllib.loads(menu().decode())
        expected['entry'][1]['args'] += ' muyu-s0-diag=0'
        self.assertEqual(tomllib.loads(disabled.decode()), expected)

    def test_rejects_missing_misplaced_or_duplicate_switch(self):
        arg = module['ARG']
        for raw in (menu(), menu(normal=f'{FLAGS} {arg}'),
                    menu(console=f'{CONSOLE} {arg} {arg}'),
                    menu(console=f'{CONSOLE} {arg}', normal=f'{FLAGS} {arg}')):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                control['disabled_menu'](raw)

    def test_rejects_an_extra_payload_change(self):
        check = control['require_only_flag_change']
        check(b'a1b', b'a0b', 1)
        for after, offset in ((b'a0c', 1), (b'a0', 1), (b'a1b', 1), (b'a0b', -1)):
            with self.subTest(after=after, offset=offset), self.assertRaises(ValueError):
                check(b'a1b', after, offset)


class S0KernelReportTests(unittest.TestCase):
    def test_requires_ci_report_and_linked_probe_to_agree(self):
        kernel = b'fixture only, not a boot image'
        sha = lambda data: hashlib.sha256(data).hexdigest()
        basic = {'gop_revision': module['GOP_REF'], 'kernel_sha256': sha(kernel),
                 'muyu_touch27': {'lift_trace': 'bounded-queue-and-display-milestones'}}
        probe = {'method': 'test fixture'}
        verifier = {'verify': lambda *_: basic, 'verify_s0_cpu_probe': lambda _: probe}
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / 'kernel').mkdir()
            (work / 'kernel/kernel.macho').write_bytes(kernel)
            for name in ('kernel.json', 'gop-build-report.json'):
                (work / 'kernel' / name).write_text('{}', encoding='utf-8')
            report = work / 'kernel/muyu-logo-verification.json'
            report.write_text(json.dumps(basic), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'linked S0 CPU probe'):
                module['verified_kernel'](work, verifier, sha)
            report.write_text(json.dumps({**basic, 'muyu_s0_cpu_probe': probe}), encoding='utf-8')
            self.assertEqual(module['verified_kernel'](work, verifier, sha), (kernel, probe))
            (work / 'kernel/kernel.macho').write_bytes(b'changed after report')
            with self.assertRaisesRegex(ValueError, 'changed during verification'):
                module['verified_kernel'](work, verifier, sha)

    def test_m6f_requires_explicit_mode_and_matching_linked_and_exported_profiles(self):
        kernel = b'diagnostic fixture only, not a boot image'
        sha = lambda data: hashlib.sha256(data).hexdigest()
        probe = {'method': 'test fixture'}
        m6f_profile = 'uncorrelated-input-and-request-stages'
        m6f = {'touch_request_trace': m6f_profile}
        legacy = {'lift_trace': 'bounded-queue-and-display-milestones'}
        basic = {'gop_revision': module['GOP_REF'], 'kernel_sha256': sha(kernel), 'muyu_touch27': m6f}
        verifier = {'verify': lambda *_: basic, 'verify_s0_cpu_probe': lambda _: probe,
                    'TOUCH_REQUEST_TRACE': m6f_profile}
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / 'kernel').mkdir()
            (work / 'kernel/kernel.macho').write_bytes(kernel)
            for name in ('kernel.json', 'gop-build-report.json'):
                (work / 'kernel' / name).write_text('{}', encoding='utf-8')
            report = work / 'kernel/muyu-logo-verification.json'
            report.write_text(json.dumps({**basic, 'muyu_s0_cpu_probe': probe}), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'M6-F requires --touch-request-trace'):
                module['verified_kernel'](work, verifier, sha)
            self.assertEqual(module['verified_kernel'](work, verifier, sha, touch_request_trace=True), (kernel, probe))
            basic['muyu_touch27'] = legacy
            with self.assertRaisesRegex(ValueError, 'CI report does not match'):
                module['verified_kernel'](work, verifier, sha, touch_request_trace=True)
            report.write_text(json.dumps({**basic, 'muyu_s0_cpu_probe': probe}), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'no verified M6-F'):
                module['verified_kernel'](work, verifier, sha, touch_request_trace=True)


if __name__ == '__main__':
    unittest.main()
