import unittest

from assess_capture_packets import packet_cost


class CapturePacketsTest(unittest.TestCase):
    def setUp(self):
        self.log = "\n".join(
            f"WADE_CAPTURE_PACKET {i * 20000},3840,25" for i in range(1, 54)
        )
        self.reports = [
            dict(
                callbacks=53,
                frames=53 * 960,
                last_native_callback_micros=1060000,
                clock_error_ms=0,
                invalid_packets=0,
                resyncs=0,
            )
        ]

    def measure(self, log):
        return packet_cost(log, self.reports, 960, 40000, 1)

    def test_counts_only_receipts_inside_half_open_window(self):
        summary = self.measure(self.log)
        self.assertEqual(summary["callbacks"], 50)
        self.assertEqual(summary["tap_ms_per_second"], 1.25)
        self.assertEqual(summary["interval_us"]["p95"], 20000)

    def test_first_receipt_can_bias_the_estimated_clock_for_the_whole_run(self):
        # The first packet arrives 10 ms late. Later receipts stay on schedule.
        self.reports[0]["clock_error_ms"] = -10
        result = self.measure(self.log.replace(" 20000,", " 30000,", 1))
        self.assertEqual(result["first_interval_us"], 10000)
        self.assertEqual(
            result["receipt_minus_estimated_packet_end_us"]["median"], -10000
        )

    def test_missing_trace_detected_even_when_packet_sizes_match(self):
        with self.assertRaisesRegex(ValueError, "counters"):
            self.measure(self.log.replace("WADE_CAPTURE_PACKET 40000,3840,25", ""))

    def test_compensating_short_and_long_packets_do_not_pass(self):
        with self.assertRaisesRegex(ValueError, "size or cost"):
            self.measure(self.log.replace("3840", "3836", 1).replace("3840", "3844", 1))
