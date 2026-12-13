#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
import runpy
import unittest
from pathlib import Path


module = runpy.run_path(str(Path(__file__).with_name('verify-muyu-logo-kernel.py')))
verify = module['verify_touch_swap_timing']
DISPLAY = b'Validate to copy\0Copy to retire\0SWAP timeouts=0\0'
DISPLAY_SYMBOLS = {'_muyu_touch27_latency_retiring', '_native_legacy_swap_timeouts'}
LIFT = b'Lift to next validate\0'
LIFT_SYMBOL = '_muyu_touch27_latency_lift'
QUEUE_SYMBOL = '_muyu_touch27_latency_queue'
REPORT_SYMBOL = '_muyu_touch27_latency_report'
REQUEST_SYMBOLS = {REPORT_SYMBOL, QUEUE_SYMBOL, '_muyu_touch27_latency_validate_begin',
                   '_muyu_touch27_latency_selected', '_muyu_touch27_latency_copy_stage',
                   '_muyu_touch27_latency_retire_end', '_muyu_touch27_latency_publish'}
REQUEST_TRACE = (b'GESTURE id=%u\0DISPLAY request=%u relation=unconfirmed\0'
                 b'event_consumed=not_observed\0uncorrelated=%u\0MuyuTouch27Latency\0END M6-F\n')
REQUEST_PROFILE = {'touch_request_trace': 'uncorrelated-input-and-request-stages'}


class VerifyTouchSwapTimingTests(unittest.TestCase):
    def test_legacy_display_and_lift_timeline(self):
        symbols = DISPLAY_SYMBOLS | {LIFT_SYMBOL}
        self.assertEqual(verify(DISPLAY + LIFT, symbols, {}),
                         {'swap_timing': 'request-paired-copy-retire-timeout'})
        lift_trace = 'bounded-queue-and-display-milestones'
        lift_rows = b'Arm to first copy:\0Lift timeline (ms after release;\0Q busy/empty=\0'
        report = verify(DISPLAY + LIFT + lift_rows, symbols | {QUEUE_SYMBOL}, {'lift_trace': lift_trace})
        self.assertEqual(report['lift_trace'], lift_trace)

    def test_request_trace_needs_no_legacy_lift_symbol_or_metric(self):
        report = verify(DISPLAY + REQUEST_TRACE, DISPLAY_SYMBOLS | REQUEST_SYMBOLS, REQUEST_PROFILE)
        self.assertEqual(report, {'swap_timing': 'request-paired-copy-retire-timeout', **REQUEST_PROFILE})

    def test_request_trace_rejects_a_legacy_metric_or_manifest(self):
        symbols = DISPLAY_SYMBOLS | REQUEST_SYMBOLS
        with self.assertRaisesRegex(ValueError, 'legacy lift metric'):
            verify(DISPLAY + REQUEST_TRACE + LIFT, symbols, REQUEST_PROFILE)
        with self.assertRaisesRegex(ValueError, 'legacy lift metric'):
            verify(DISPLAY + REQUEST_TRACE, symbols, {**REQUEST_PROFILE, 'lift_trace': 'legacy'})

    def test_request_trace_rejects_missing_stage_or_report_hook(self):
        data = DISPLAY + REQUEST_TRACE
        symbols = DISPLAY_SYMBOLS | REQUEST_SYMBOLS
        with self.assertRaisesRegex(ValueError, 'event_consumed=not_observed'):
            verify(data.replace(b'event_consumed=not_observed', b''), symbols, REQUEST_PROFILE)
        with self.assertRaisesRegex(ValueError, REPORT_SYMBOL):
            verify(data, symbols - {REPORT_SYMBOL} | {LIFT_SYMBOL}, REQUEST_PROFILE)
        for symbol in REQUEST_SYMBOLS:
            with self.subTest(symbol=symbol), self.assertRaisesRegex(ValueError, symbol):
                verify(data, symbols - {symbol}, REQUEST_PROFILE)


class VerifyGopTouchTraceTests(unittest.TestCase):
    def setUp(self):
        from muyu_gop_touch_trace import (GOP_REVISION, GOP_SOURCE, GOP_SOURCE_SHA256,
                                          STAGED_SOURCE, STAGED_SOURCE_SHA256, STAGING_HELPER)

        helper_hash = module['sha'](Path(__file__).resolve().parents[1] / STAGING_HELPER)
        self.trace = dict(revision=GOP_REVISION, source=GOP_SOURCE.as_posix(), source_sha256=GOP_SOURCE_SHA256,
                          staged_source=STAGED_SOURCE.as_posix(), staged_sha256=STAGED_SOURCE_SHA256,
                          helper_sha256=helper_hash)
        self.build = dict(gop_revision=GOP_REVISION, gop_touch_trace=self.trace,
                          source_sha256={GOP_SOURCE.as_posix(): GOP_SOURCE_SHA256,
                                         STAGED_SOURCE.as_posix(): STAGED_SOURCE_SHA256,
                                         STAGING_HELPER.as_posix(): helper_hash})

    def test_accepts_exact_reviewed_source_and_staging_provenance(self):
        self.assertEqual(module['verify_gop_touch_trace'](self.build), self.trace)

    def test_rejects_missing_or_modified_provenance(self):
        for field in self.trace:
            for value in (None, 'changed'):
                altered = dict(self.trace)
                if value is None:
                    del altered[field]
                else:
                    altered[field] = value
                with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, 'provenance'):
                    module['verify_gop_touch_trace']({**self.build, 'gop_touch_trace': altered})
        with self.assertRaisesRegex(ValueError, 'provenance'):
            module['verify_gop_touch_trace']({**self.build, 'gop_revision': 'older'})
        with self.assertRaisesRegex(ValueError, 'provenance'):
            module['verify_gop_touch_trace']({**self.build, 'gop_touch_trace': None})

    def test_rejects_missing_or_modified_build_source_hash(self):
        for path in self.build['source_sha256']:
            for value in (None, 'changed'):
                altered = dict(self.build['source_sha256'])
                if value is None:
                    del altered[path]
                else:
                    altered[path] = value
                with self.subTest(path=path, value=value), self.assertRaisesRegex(ValueError, 'build source hash'):
                    module['verify_gop_touch_trace']({**self.build, 'source_sha256': altered})


if __name__ == '__main__':
    unittest.main()
