#!/usr/bin/env python3
"""Check that identical late wakes receive different measured explanations."""
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from assess_stalls import read_trace, rebase_episode


def batch(frame, begin, armed, woke, work, steps=11):
    done = woke + work
    return dict(generation=1, frame=frame, steps=steps, begin_us=begin, deadline_us=begin + 33333,
                armed_us=armed, woke_us=woke, before_us=woke, advance_us=woke, copy_us=done, done_us=done,
                solver_ns=work * 1000, solver_cpu_ns=work * 1000, release_ns=0, release_cpu_ns=0,
                transfer_us=0, previous_trace_us=0)


class StallAccountingTest(unittest.TestCase):
    def test_idle_wake(self):
        rows = [batch(1, 0, 0, 0, 20000), batch(1, 33333, 20001, 200000, 0, steps=0)]
        result = rebase_episode(rows, 1)
        self.assertEqual(result['preceding_batches'], 0)
        self.assertEqual(result['clock_shift_ms'], result['balance_ms']['initial_wake_lateness'])

    def test_inherited_solver_debt(self):
        rows = [batch(1, 0, 0, 0, 200000), batch(1, 33333, 200000, 200000, 0, steps=0)]
        result = rebase_episode(rows, 1)
        self.assertEqual(result['preceding_batches'], 1)
        self.assertEqual(result['clock_shift_ms'], result['balance_ms']['solver_minus_batch_budget'])

    def test_two_overruns_accumulate(self):
        rows = [batch(1, 0, 0, 0, 100000), batch(2, 33333, 100000, 100000, 100000),
                batch(2, 66666, 200000, 200000, 0, steps=0)]
        result = rebase_episode(rows, 2)
        self.assertEqual(result['preceding_batches'], 2)
        self.assertAlmostEqual(result['balance_ms']['solver_minus_batch_budget'], 133.334)
        self.assertEqual(result['balance_ms']['between_batches'], 0)

    def test_missing_batch_fails(self):
        rows = [batch(1, 0, 0, 0, 20000), batch(3, 66666, 60000, 66666, 20000)]
        with TemporaryDirectory() as tmp:
            trace = Path(tmp) / 'trace.csv'
            with trace.open('w') as stream:
                writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
            with self.assertRaisesRegex(ValueError, 'Missing/reordered'):
                read_trace(trace)


if __name__ == '__main__':
    unittest.main()
