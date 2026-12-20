#!/usr/bin/env python3
import argparse
import hashlib
import runpy
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[1]
module = runpy.run_path(str(SCRIPT.with_name('muyu_gop_touch_trace.py')))
SOURCE = ROOT.parent / 'pinned-gop-framebuffer/NativeLegacyDisplay.cpp'


class MuyuGopTouchTraceTests(unittest.TestCase):
    def setUp(self):
        self.source = SOURCE
        self.original = self.source.read_bytes()
        self.staged = module['instrument_gop_source'](self.original)

    def test_source_is_the_pinned_official_input(self):
        self.assertEqual(hashlib.sha256(self.original).hexdigest(), module['GOP_SOURCE_SHA256'])
        self.assertEqual(module['GOP_REVISION'], '2848d67262707487eabdfc2eca4a84da49348bd2')

    def test_hooks_are_unique_and_do_not_change_copy_control_flow(self):
        result = self.staged.decode()
        self.assertEqual(result.count('muyu_touch27_latency_validate_begin(request);'), 1)
        self.assertEqual(result.count('muyu_touch27_latency_selected(request);'), 1)
        self.assertEqual(result.count(module['BEGIN_COPY']), 4)
        self.assertEqual(result.count(module['END_COPY']), 3)
        self.assertLess(result.index('muyu_touch27_latency_validate_begin(request);'),
                        result.index('// Qualified original request fields'))
        self.assertLess(result.index(module['BEGIN_COPY']),
                        result.index('native_legacy_fill_pixels(', result.index(module['BEGIN_COPY'])))
        self.assertLess(result.index('native_legacy_fill_pixels('), result.index(module['END_COPY']))
        self.assertIn('if(!touchCopyStarted) ' + module['BEGIN_COPY'], result)
        self.assertIn(module['END_COPY'] + '\n            '
                      + 'native_legacy_copy_timing_observed(copyEnd-copyStart,stored);}', result)
        self.assertEqual(result.count('return;'), self.original.decode().count('return;'))
        self.assertEqual(result.count('native_legacy_transfer_observed('),
                         self.original.decode().count('native_legacy_transfer_observed('))
        self.assertIn('kIOMapAnywhere|kIOMapReadOnly|kIOMapCopybackCache', result)
        self.assertIn('#if defined(NATIVE_LEGACY_CANCEL_SWAPS) && NATIVE_LEGACY_CANCEL_SWAPS', result)

    def test_blank_half_plain_and_differential_copy_boundaries(self):
        result = self.staged.decode()
        blank = result.index('if(!surface) {\n            // Validated blank swap')
        half = result.index('        if(half) {\n            if(!native_legacy_prepare_scanout())')
        regular = result.index('        uint64_t stored=UINT64_MAX;')
        for start, end, function in ((blank, half, 'native_legacy_fill_pixels('),
                                     (half, regular, 'convertHalfRows('),
                                     (regular, result.index('    void finishGpuSwap('), 'native_legacy_copy_pixels(')):
            phase = result[start:end]
            self.assertLess(phase.index(module['BEGIN_COPY']), phase.index(function))
            self.assertLess(phase.index(function), phase.index(module['END_COPY']))
            self.assertLess(phase.index('kIOReturnBadArgument,request,0);return;'), phase.index(module['END_COPY']))
        diff = result.index('stored=native_legacy_copy_diff(')
        self.assertLess(result.index('bool touchCopyStarted=false;'), diff)
        self.assertLess(result.index('touchCopyStarted=true;'), diff)
        self.assertLess(diff, result.index('if(!touchCopyStarted) ' + module['BEGIN_COPY']))
        self.assertIn(module['STORE_BARRIER'] + '\n            ' + module['END_COPY'], result)

    def test_retirement_uses_a_detached_id_across_original_completion(self):
        result = self.staged.decode()
        activate = result.index('if(!activateOnlyPendingSwap(request))return false;')
        detach = result.index('const uint64_t touchRetireId=muyu_touch27_latency_retiring(request);')
        complete = result.index('IOMobileFramebufferLegacy::completeCurrentSwap();')
        finish = result.index('muyu_touch27_latency_retire_end(touchRetireId);')
        observed = result.index('native_legacy_retirement_observed(this);')
        self.assertLess(activate, detach)
        self.assertLess(detach, complete)
        self.assertLess(complete, finish)
        self.assertLess(finish, observed)
        self.assertEqual(result.count('muyu_touch27_latency_retiring(request)'), 1)
        self.assertEqual(result.count('muyu_touch27_latency_retire_end(touchRetireId)'), 1)

    def test_rejects_modified_or_ambiguous_input(self):
        with self.assertRaisesRegex(ValueError, 'exact reviewed'):
            module['instrument_gop_source'](self.original + b'// changed')
        globals_ = module['instrument_gop_source'].__globals__
        old_hash = globals_['GOP_SOURCE_SHA256']
        duplicate_anchor = '    bool validateSwap(const OriginalLegacySwapRequest *request) override {\n'
        ambiguous = self.original.replace(duplicate_anchor.encode(),
                                          (duplicate_anchor + duplicate_anchor).encode(), 1)
        globals_['GOP_SOURCE_SHA256'] = hashlib.sha256(ambiguous).hexdigest()
        try:
            with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
                module['instrument_gop_source'](ambiguous)
        finally:
            globals_['GOP_SOURCE_SHA256'] = old_hash

    def test_staging_is_deterministic_and_does_not_mutate_official_source(self):
        before = hashlib.sha256(self.source.read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory(prefix='muyu-gop-touch-trace-') as directory:
            first, source_hash, staged_hash = module['stage_gop_source'](self.source, Path(directory))
            second, source_hash_again, staged_hash_again = module['stage_gop_source'](self.source, Path(directory))
            self.assertEqual(first, second)
            self.assertEqual(source_hash, source_hash_again)
            self.assertEqual(staged_hash, staged_hash_again)
            self.assertEqual(first.read_bytes(), self.staged)
            self.assertEqual(staged_hash, hashlib.sha256(first.read_bytes()).hexdigest())
            self.assertEqual(source_hash, before)
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), before)

    def test_arm_driver_option_is_explicit_and_source_scoped(self):
        source = (ROOT / 'scripts/build-arm-driver.py').read_text()
        self.assertIn("parser.add_argument('--native-legacy-display-source'", source)
        self.assertIn('staged_source != ROOT / STAGED_SOURCE', source)
        self.assertIn("hashlib.file_digest(stream, 'sha256').hexdigest() != STAGED_SOURCE_SHA256", source)
        self.assertIn("if component == 'NativeLegacyDisplay' and args.native_legacy_display_source:", source)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Test observation hooks against the exact pinned official GOP source')
    parser.add_argument('--source', type=Path, default=SOURCE,
                        help='Pinned GopFramebuffer NativeLegacyDisplay.cpp checkout')
    options, test_arguments = parser.parse_known_args()
    SOURCE = options.source.resolve()
    if not SOURCE.is_file():
        parser.error(f'The pinned GOP source is missing: {SOURCE}. Supply --source with the reviewed checkout.')
    unittest.main(argv=[str(SCRIPT), *test_arguments])
