"""Boundary checks for preserving source time across measured scheduler stalls."""

import csv
from pathlib import Path
import tempfile
import unittest

from replay_catchup import Batch, BIN, elapsed, replay


class Ring:
    def deliver(self, now):
        self.oldest = now - 768000
        return self.oldest

    def sample(self, start, count):
        missing = sum(start + i * BIN < self.oldest for i in range(count))
        return missing, bytes(count * 8)


class CatchupTest(unittest.TestCase):
    def simulate(self, lag, policy):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'trial'
            rows = [Batch(1, 0, 0, 0, elapsed(1) + lag), Batch(2, 0, 0, 0, 1000)]
            stats, requests = replay(rows, (1000000, 1000000), Ring(), policy, out)
            with (out / 'batches.csv').open() as stream:
                recorded = list(csv.DictReader(stream))
            self.assertEqual(int(recorded[1]['steps']), 11)
            return stats, requests

    def test_strict_wake_threshold_and_contiguous_recovery(self):
        for lag, shifted in ((120000, 0), (120001, 120001)):
            stats, _ = self.simulate(lag, 'reset')
            self.assertEqual(stats['skipped_us'], shifted)
        stats, requests = self.simulate(150000, 'retain')
        self.assertEqual(requests[0][0] + requests[0][1] * BIN, requests[1][0])
        self.assertEqual(stats['resets'], 0)
        self.assertGreater(stats['final_debt_us'], 0)
        self.assertIsNone(stats['episodes'][0]['recovery_us'])

    def test_partial_eviction_retries_whole_batch_at_new_baseline(self):
        # Frame 2 starts reading 333 us earlier than nominal batch time minus lookbehind.
        intact, _ = self.simulate(687667, 'retain')
        expired, requests = self.simulate(687668, 'retain')
        self.assertEqual(intact['resets'], 0)
        self.assertEqual(
            (expired['expired_reads'], expired['resets'], expired['missing_steps']), (1, 1, 0)
        )
        self.assertEqual(requests[1][0] - requests[0][0], 33000 + 687668)

    def test_cap_only_rebases_above_250_ms(self):
        for lag, resets in ((250000, 0), (250001, 1)):
            stats, _ = self.simulate(lag, 'cap250')
            self.assertEqual(stats['resets'], resets)
            self.assertEqual(stats['expired_reads'], 0)
