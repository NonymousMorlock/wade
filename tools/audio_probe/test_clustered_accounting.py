"""Accounting for a snapshot held across repeated Scene ticks."""

import unittest

from assess_clustered_stalls import Tick, exposure


class SceneExposureTest(unittest.TestCase):
    def test_age_crosses_threshold_between_ticks_and_resets_on_new_input(self):
        ticks = [
            Tick(t, f, s, c, 1)
            for t, f, s, c in [
                (180000, 1, 150000, 100000),
                (220000, 1, 150000, 100000),
                (300000, 2, 290000, 200000),
                (340000, 2, 290000, 200000),
                (400000, 3, 380000, 360000),
            ]
        ]
        actual = exposure(ticks, 210000, 390000)
        self.assertEqual(
            actual["above_us"], {"100000": 180000, "150000": 90000, "250000": 0}
        )
        self.assertEqual(actual["longest_held_snapshot_us"], 90000)
        self.assertEqual(actual["peak_held_age_us"], 200000)

    def test_require_bracketing_ticks_and_known_callback(self):
        ticks = [Tick(100, 1, 90, 0, 0), Tick(200, 2, 190, 130, 1)]
        for span in [(99, 150), (110, 201), (110, 150)]:
            with self.assertRaises(ValueError):
                exposure(ticks, *span)
