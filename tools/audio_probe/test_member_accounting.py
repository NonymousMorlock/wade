"""Accounting cases specific to overlapping members and sampling uncertainty."""
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from assess_members import body_times, ledger, regions


def member(i, cpu, queue):
    r = dict(step=1, region=1, phase=0, member=i, tid=i+1, cpu_begin=i, cpu_end=i,
             dispatch_ns=0, return_ns=1100000, begin_before_ns=0, begin_after_ns=20000,
             end_before_ns=1020000, end_after_ns=1050000, thread_cpu_ns=cpu, runqueue_ns=queue,
             voluntary=0, involuntary=1, barrier_ns=100000)
    return dict(r, **body_times(r))


class MemberAccounting(unittest.TestCase):
    def test_overlapping_members_use_a_union_lower_bound(self):
        rows = [member(i, 100000, 900000) for i in range(4)]
        report = ledger([rows])
        self.assertEqual(report['any_runnable_lower_ns'], 840000)
        self.assertEqual(sum(report['latest_body'].values()), 1100000)
        self.assertEqual(report['region_ns'], 1100000)

    def test_preemption_inside_read_has_no_guaranteed_body_delay(self):
        self.assertEqual(member(0, 900000, 50000)['queue_lower_ns'], 0)

    def test_inconsistent_counters_leave_body_unclassified(self):
        r = member(0, 950000, 500000)
        self.assertEqual(r['inconsistent'], 1)
        self.assertEqual(r['uncertain_ns'], r['body_ns'])

    def test_residual_keeps_the_counter_allowance(self):
        r = member(0, 10000, 20000)
        self.assertEqual(r['residual_lower_ns'], 950000)

    def test_incomplete_team_is_rejected(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'members.csv'
            rows = [member(i, 900000, 50000) for i in range(3)]
            with path.open('w') as stream:
                writer = csv.DictWriter(stream, rows[0])
                writer.writeheader()
                writer.writerows(rows)
            with self.assertRaisesRegex(ValueError, 'Missing, duplicate'):
                list(regions(path, 1))

    def test_callback_before_dispatch_is_rejected(self):
        row = member(0, 900000, 50000)
        row['dispatch_ns'] = row['begin_after_ns']
        with self.assertRaisesRegex(ValueError, 'timestamps outside region'):
            body_times(row)


if __name__ == '__main__':
    unittest.main()
