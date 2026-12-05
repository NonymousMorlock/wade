#!/usr/bin/env python3
"""Exercise the probe's failure boundary without running an expensive simulation."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

BINARY = None


class ProbeFailureBoundary(unittest.TestCase):
    def run_config(self, root, config, destination):
        path = root / "input.json"
        path.write_text(json.dumps(config))
        return subprocess.run([str(BINARY), str(path), str(destination)],
                              capture_output=True, text=True, timeout=10)

    def test_invalid_physics_does_not_create_output(self):
        for config in ({"nu_m2_s": -1.}, {"dt_s": .01}, {"frequency_hzz": 6.},
                       {"pressure_error_percent": 0.}, {"paced": True},
                       {"runtime_snapshot_hz": 2000.}):
            with self.subTest(config=config), tempfile.TemporaryDirectory() as name:
                root = Path(name)
                dest = root / "result"
                result = self.run_config(root, config, dest)
                self.assertEqual(result.returncode, 1)
                self.assertIn("Fluid probe:", result.stderr)
                self.assertFalse(dest.exists())

    def test_existing_results_cannot_be_overwritten(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            dest = root / "result"
            dest.mkdir()
            sentinel = dest / "summary.json"
            sentinel.write_text("existing evidence\n")
            result = self.run_config(root, {}, dest)
            self.assertEqual(result.returncode, 1)
            self.assertIn("already exists", result.stderr)
            self.assertEqual(sentinel.read_text(), "existing evidence\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=Path(__file__).resolve().parents[2] /
                        ".local/fluid_probe/double/bin/wade_fluid_probe")
    args = parser.parse_args()
    BINARY = args.binary.resolve()
    unittest.main(argv=[__file__])
