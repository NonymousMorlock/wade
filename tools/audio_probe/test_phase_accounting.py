"""Regression cases for overlapping parallel timing and partial native traces."""
import csv
from pathlib import Path
import tempfile
import unittest

from assess_phases import INTERVALS, PHASES, native_batches, timed


class PhaseAccountingTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'steps.csv'
        self.step = dict(step=1, offset=0, count=1, applied=0, start_ns=10000, end_ns=30000,
                         p_iter=2, d_iter=1, v_iter=0, p_ns=10000, d_ns=4000, v_ns=1000)
        for phase in PHASES:
            self.step[phase + '_regions'] = 1
            for key, value in zip(INTERVALS, [400, 200, 300], strict=True):
                self.step[f'{phase}_{key}_ns'] = value

    def batch(self, **changes):
        row = dict(self.step, **changes)
        with self.path.open('w') as stream:
            out = csv.DictWriter(stream, row)
            out.writeheader()
            out.writerow(row)
        return next(native_batches(self.path, 1))

    def test_return_tail_is_separate_from_observed_wait(self):
        row = timed(self.batch(), 21000)
        self.assertEqual(row['observed_wait_ns'], 2400)
        self.assertEqual(row['other_ns'], 5000)
        self.assertEqual(row['tracing_and_entry_ns'], 1000)

    def test_rejects_double_charged_phase(self):
        with self.assertRaisesRegex(ValueError, 'phase accounting'):
            self.batch(d_barrier_ns=8000)

    def test_rejects_truncated_batch(self):
        with self.assertRaisesRegex(ValueError, 'Incomplete native batch'):
            self.batch(count=2)

    def test_rejects_impossible_solver_duration(self):
        with self.assertRaisesRegex(ValueError, 'exceed'):
            timed(self.batch(), 18000)


if __name__ == '__main__':
    unittest.main()
