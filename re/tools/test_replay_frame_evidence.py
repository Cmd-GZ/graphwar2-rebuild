"""Synthetic controls for replay frame recognition. No local game or replay data."""

import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    import numpy as np
    import replay_frame_evidence as frames
    from test_frame_diff import capture
except ModuleNotFoundError as exc:
    if __name__ == "__main__" or exc.name not in {"PIL", "numpy"}:
        raise
    raise unittest.SkipTest("pixel tests require Pillow and NumPy") from exc


class ReplayFrames(unittest.TestCase):
    def test_identical_but_wrong_pages(self):
        with TemporaryDirectory() as tmp:
            pair = Path(tmp)
            for side in frames.SIDES:
                root = pair / side
                m = capture(root, side, frames.SCREENS, "replay")
                m["replays_seeded"] = frames.SNAPSHOT_REPLAYS
                m["replay_sha256"] = frames.frozen_digests(frames.SNAPSHOT_REPLAYS)
                (root / "manifest.json").write_text(json.dumps(m))
            ref = json.loads(frames.FIXTURE.read_bytes())["vulkan"]
            ref.update({k: m[k] for k in frames.CONDITIONS})
            with patch.object(frames, "verify_tree"):
                report = frames.check_pair(pair, ref, False)
                self.assertEqual(report["pixel_exit"], 0)
                self.assertEqual(report["exit_code"], 1)
                for side in frames.SIDES:
                    rows = report["observations"][side]
                    self.assertFalse(rows["observations_match"])
                    for name in frames.SCREENS:
                        self.assertEqual(rows["pages"][name], [("unmatched", None)] * 3)
                with self.assertRaisesRegex(ValueError, "wrong replay mode"):
                    frames.inspect(pair / "original", "original", ref, True)
                ref["renderer"] = "different"
                with self.assertRaisesRegex(ValueError, "renderer"):
                    frames.inspect(pair / "original", "original", ref, False)

    def test_caret_and_unrelated_pixels(self):
        for label, x in frames.CARETS.items():
            rgb = np.zeros((1160, 1920, 3), dtype=np.uint8)
            rgb[1066:1156, x : x + 3] = (17, 33, 27)
            ref = {
                label: {"text": frames.digest(rgb[1066:1156, 310:1734]), "loaded": frames.digest(rgb)}
            }
            self.assertEqual(frames.formula(rgb, ref, True), (label, "background"))
            rgb[1066:1156, x : x + 3] = 255
            self.assertEqual(frames.formula(rgb, ref, True), (label, "white"))
            for i, j in [(1066, x), (1155, x + 2), (1066, x - 1), (1155, x + 3)]:
                rgb[i, j, 0] ^= 1
                self.assertEqual(frames.formula(rgb, ref, True)[0], "unmatched")
                self.assertEqual(frames.formula(rgb, ref, False)[0], "unmatched")
                rgb[i, j, 0] ^= 1
            rgb[0, 0, 0] = 1
            self.assertEqual(frames.formula(rgb, ref, True)[0], "unmatched")
            self.assertEqual(frames.formula(rgb, ref, False), (label, "white"))

    def test_unchanged_regions_do_not_excuse_a_pixel_failure(self):
        def fail_pixel_gate(argv):
            result = {
                "screens": {s: {"paired_diff_px": [9000, 0, 0]} for s in frames.SCREENS},
                "compared": frames.SCREENS,
                "not_compared": [],
                "exit_code": 1,
                "thresholds_ok": True,
            }
            Path(argv[argv.index("--json") + 1]).write_text(json.dumps(result))
            return 1

        with (
            patch.object(frames, "frame_diff", side_effect=fail_pixel_gate),
            patch.object(frames, "inspect", return_value={"observations_match": True}),
        ):
            self.assertEqual(frames.check_pair(Path("."), {}, True)["exit_code"], 1)

    def test_replays_in_both_original_homes(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            hashes = {n: sha256(n.encode()).hexdigest() for n in frames.SNAPSHOT_REPLAYS}
            with patch.object(frames, "frozen_digests", return_value=hashes):
                for selector in [frames.user_replays_dir, frames.legacy_replays_dir]:
                    path = Path(selector("original", root / "home"))
                    path.mkdir(parents=True)
                    for n in hashes:
                        (path / n).write_bytes(n.encode())
                frames.verify_tree(root, "original")
                (path / "extra").write_bytes(b"extra")
                with self.assertRaisesRegex(ValueError, "file set"):
                    frames.verify_tree(root, "original")
                (path / "extra").unlink()
                (path / frames.SNAPSHOT_REPLAYS[0]).write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "retained replay digest"):
                    frames.verify_tree(root, "original")


if __name__ == "__main__":
    unittest.main()
