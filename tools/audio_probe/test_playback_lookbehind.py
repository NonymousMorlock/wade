import unittest

from assess_playback_lookbehind import controls, window
from test_default_accounting import endpoint


def report(batch, bins, events=0, skipped=0, epoch=1, missing=0):
    return dict(
        endpoint(batch, bins, events, epoch),
        drive_clock_skipped_us=skipped,
        simulation_s=(batch * 100 // 9) * 0.003,
        missing_drive_steps=missing,
        seconds=10,
        worker_headroom=0.32,
        native_delivery_to_scene_p95_ms=97,
        native_delivery_to_scene_max_ms=121,
        input_bin_age_estimate_p95_ms=106,
    )


class PlaybackAccountingTest(unittest.TestCase):
    def test_exact_shift_agrees_with_quantized_pcm(self):
        left = report(90, 960)
        right = report(99, 1157, 2, 291001)
        self.assertEqual(window(left, right, "steady")["skipped_us"], 291001)
        with self.assertRaisesRegex(ValueError, "source-frame progression"):
            window(left, dict(right, drive_clock_skipped_us=297000), "steady")

    def test_control_resets_source_frames_and_preserves_worker_counters(self):
        left = report(90, 960, 1, 150001, missing=7)
        right = report(99, 50, 1, 150001, epoch=2, missing=27)
        row = window(left, right, "seek")
        self.assertEqual(
            (row["steps"], row["missing"], row["skipped_us"]), (100, 20, 0)
        )
        self.assertIsNone(row["pcm_shift_bounds_ms"])
        with self.assertRaisesRegex(ValueError, "rebase count"):
            window(left, dict(right, drive_clock_skipped_us=152000), "seek")

    def test_epoch_change_requires_the_expected_playhead_jump(self):
        def audio(second, position, epoch):
            return dict(
                micros=second * 1000000,
                playhead_us=position * 1000000,
                session=2,
                epoch=epoch,
                source="music",
                transport="native",
            )

        rows = [audio(29, 29, 1), audio(31, 41, 2), audio(59, 69, 2), audio(61, 1, 3)]
        metrics = [dict(worker_sample_us=(10 * i + 9) * 1000000) for i in range(7)]
        actions = [
            dict(
                action="seek",
                before=rows[0],
                after=rows[1],
                preceding_report=3,
                click_monotonic_ns=30_000_000_000,
            ),
            dict(
                action="restart",
                before=rows[2],
                after=rows[3],
                preceding_report=6,
                click_monotonic_ns=60_000_000_000,
            ),
        ]
        self.assertEqual(controls(rows, metrics, actions)[1], 0)
        rows.insert(3, audio(60, 70, 2))
        self.assertEqual(controls(rows, metrics, actions)[1], 0)
        rows[1]["playhead_us"] = 31000000
        with self.assertRaisesRegex(ValueError, "advance ten"):
            controls(rows, metrics, actions)


if __name__ == "__main__":
    unittest.main()
