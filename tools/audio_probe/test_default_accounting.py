"""Regression cases for clock shifts inferred from quantized PCM endpoints."""
import unittest

from assess_default_profile import clock_shift, deadline_debt, input_origin


def endpoint(batch, bins, rebases, epoch=1):
    return dict(worker_batch=batch, session=1, drive_epoch=epoch, drive_source_frame=bins*144,
                drive_clock_resyncs=rebases)


class DefaultAccountingTest(unittest.TestCase):
    def test_deadline_uses_scheduled_cadence_and_rounds_audio_end_up(self):
        # At batch 8, 88 physical steps span 264 ms, deadline is 266667 us.
        row = dict(endpoint(8, 88, 0), audio_lookbehind_ms=80, worker_sample_us=354667)
        self.assertEqual(deadline_debt(row, 1000), [7.0, 9.999])
        self.assertEqual(deadline_debt(dict(row, worker_sample_us=300000), 1000), [0, 0])

    def test_native_clock_origin_must_agree_across_callbacks(self):
        a = dict(session=1, epoch=1, frames=3, last_native_callback_micros=1064, clock_error_ms=.001)
        self.assertEqual(input_origin([a], 1, 1), 1000)
        with self.assertRaisesRegex(ValueError, 'one native clock origin'):
            input_origin([a, dict(a, clock_error_ms=.002)], 1, 1)

    def test_exact_cadence_across_eleven_and_twelve_step_batches(self):
        self.assertEqual(clock_shift(endpoint(8, 41, 2), endpoint(10, 64, 2)), [0, 0])
        with self.assertRaisesRegex(ValueError, 'without a recorded'):
            clock_shift(endpoint(8, 41, 2), endpoint(10, 65, 2))

    def test_two_rebases_have_one_endpoint_rounding_error(self):
        # Nine batches advance 100 steps. Another 97 bins span 291 ms.
        self.assertEqual(clock_shift(endpoint(90, 960, 1), endpoint(99, 1157, 3)), [288, 294])
        with self.assertRaisesRegex(ValueError, 'rebase count'):
            clock_shift(endpoint(90, 960, 1), endpoint(99, 1100, 3))

    def test_rebase_at_threshold_and_missing_or_reset_clock(self):
        self.assertEqual(clock_shift(endpoint(90, 960, 1), endpoint(99, 1100, 2)), [120, 123])
        self.assertIsNone(clock_shift(endpoint(90, 960, 1), endpoint(99, 1100, 2, epoch=2)))
        self.assertIsNone(clock_shift(endpoint(90, 0, 1), endpoint(99, 1100, 2)))
