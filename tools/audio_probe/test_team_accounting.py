"""Check team placement and the timing boundary used for the headroom comparison."""
import csv
from pathlib import Path
import tempfile
import unittest

from probe_team_size import affinity_records, batch_costs


class TeamAccountingTest(unittest.TestCase):
    def test_affinity_requires_every_member_on_its_assigned_cpu(self):
        log = 'WADE_TEAM 1 2 3\nWADE_TEAM 0 2 1\n'
        self.assertEqual(affinity_records(log, 2, [1, 3, 5, 7]), 2)
        for bad in (log.splitlines()[0], log.replace('1 2 3', '1 2 1'), log.replace('0 2', '0 4')):
            with self.assertRaises(ValueError):
                affinity_records(bad, 2, [1, 3, 5, 7])

    def test_native_work_includes_release_and_snapshot_after_warmup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with (root / 'replay.csv').open('w') as stream:
                writer = csv.writer(stream)
                writer.writerow(['frame', 'step', 'solver_ns', 'release_ns', 'snapshot_ns'])
                for frame in range(1, 32):
                    solver = 100_000_000 if frame == 1 else 20_000_000
                    writer.writerow([frame, frame * 100 // 9, solver, 1_000_000, 2_000_000])
            result = batch_costs(root, 31, 1)
            self.assertEqual(result['over_frame_budget'], 0)
            self.assertEqual(result['median_ms'], 23)
            self.assertEqual(result['p95_ms'], 23)
            self.assertAlmostEqual(result['one_second_headroom'][0], 1 - 690 / 999)
            with self.assertRaisesRegex(ValueError, 'population'):
                batch_costs(root, 32, 1)
