import unittest

from assess_lookbehind import Read, samples


class LookbehindTest(unittest.TestCase):
    def test_microsecond_boundary_and_expired_history(self):
        # Four bins remain, while the worker needs three. A request can
        # underflow the oldest bin as well as overrun the newest one.
        for start, expected in [
            (10000, (0, 0)),
            (13000, (0, 0)),
            (9999, (1, 0)),
            (13001, (1, 0)),
            (16001, (1, 1)),
            (1000, (0, 3)),
        ]:
            read = Read(start, 3, 5, 10000, 22000, sum(expected), 0)
            self.assertEqual(read.incomplete(), expected)
            lo, hi = read.bounds(50000)
            self.assertEqual(lo <= 50000 <= hi, expected == (0, 0))

    def test_missing_first_step_can_still_have_callback(self):
        reads = samples("WADE_AUDIO_HISTORY 7000,2,4,10000,16000,1,16010")
        self.assertEqual(reads[0].incomplete(), (0, 1))
        with self.assertRaises(ValueError):
            samples("WADE_AUDIO_HISTORY 7000,2,4,10000,16000,1,0")

    def test_partial_final_step_has_no_callback(self):
        with self.assertRaises(ValueError):
            samples("WADE_AUDIO_HISTORY 10001,2,4,10000,16000,1,16010")
        with self.assertRaises(ValueError):
            samples("WADE_AUDIO_HISTORY 10001,2,4,10000,16000,0,0")
        self.assertEqual(
            samples("WADE_AUDIO_HISTORY 10001,2,4,10000,16000,1,0")[0].missing, 1
        )

    def test_empty_startup_ring(self):
        self.assertEqual(
            samples("WADE_AUDIO_HISTORY 1000000,11,5,0,0,11,0")[0].incomplete(), (0, 11)
        )


if __name__ == "__main__":
    unittest.main()
