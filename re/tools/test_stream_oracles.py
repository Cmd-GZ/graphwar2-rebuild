"""Make sure optimized checks reach each platform and detect changes outside Linux."""

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import stream_buffer_oracle as oracle


class FrameTargets(unittest.TestCase):
    def simulate(self, altered):
        visits = []

        def run(driver, corpus, version):
            self.assertEqual(len(corpus), 74)
            visits.append((driver.name, version))
            return [{"length": 7 if visits[-1] == altered else 8}]

        def buffer(name, *_):
            return SimpleNamespace(name=name)

        slices = {a: SimpleNamespace(arch=a) for a in ("x86_64", "arm64")}
        history = {version: slices for version in ("2.0.53", "2.0.54", "2.0.57", "2.0.60")}
        with (
            patch.object(sys, "argv", ["stream_buffer_oracle.py", "--check", "--history"]),
            patch("macos_history.load", return_value=(history, None)),
            patch.object(oracle, "linux_sites"),
            patch.object(oracle, "Buffer", buffer),
            patch.object(oracle, "run", run),
            patch.object(oracle, "serializer_failure"),
            patch.object(oracle, "jsonl") as check_output,
        ):
            oracle.main()
            check_output.assert_called_once_with(oracle.DIR / "stream_buffer_truth.jsonl", [{"length": 8}], False)
        return visits

    def test_every_slice_runs_and_any_changed_target_fails(self):
        expected = [("Linux", "60"), ("Android", "60"), ("Windows", "60")]
        expected += [("macOS " + a, v) for v in ("53", "54", "57", "60") for a in ("x86_64", "arm64")]
        self.assertEqual(self.simulate(None), expected)
        for site in expected[1:]:
            with self.subTest(site=site), self.assertRaisesRegex(AssertionError, "frame trace"):
                self.simulate(site)


if __name__ == "__main__":
    unittest.main()
