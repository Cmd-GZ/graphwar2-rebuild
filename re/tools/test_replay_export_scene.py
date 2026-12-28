"""Counterexamples for the writer trace and decoded stream comparison."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from replay_export_scene import check_writes, frames, placeholder_pair


def sample(size):
    # Use explicit independent counts for this control: one non-output encode
    # per file. The fourth encoder type is OpenH264's videoFrameTypeSkip.
    rows = [["button"]]
    for length, repetitions, step in ((4, 1, 16), (3, 30, 500)):
        count = stamp = index = 0
        for _ in range(length):
            block = [[count, stamp]]
            kinds = []
            for _ in range(repetitions):
                kinds.append(4 if index == 1 else 3)
                if index != 1:
                    count += 42
                index += 1
                stamp += step
                block.append([count, stamp])
            rows.append(dict(writes=block, types=kinds))
    media = [("h264", *size, 3), ("h264", *size, 89), ("png", *size, 1)]
    return rows, media


class WriterChecks(unittest.TestCase):
    size = (960, 640)

    def test_placeholder_scene_changes_only_temporary_linux_libraries(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            template, client = work / "template", work / "client"
            template.mkdir()
            client.mkdir()
            player, original = "libgw2_rebuild.so", "libgraphwarrust.so"
            extension = "gw2rebuild.gdextension"
            config = f"res://{player}\n" * 2 + f"res://android/arm64-v8a/{player}\n"
            (template / extension).write_text(config)
            (template / player).write_bytes(b"staged")
            (work / original).write_bytes(b"reference")
            (client / player).write_bytes(b"player")
            with self.assertRaises(FileNotFoundError):
                placeholder_pair(work, template, client)
            with patch("clean_player.verify_placeholders") as verify:
                a, b = placeholder_pair(work, template, client)
                verify.assert_called_once_with(template / "assets")
            self.assertEqual((a[2] / original).read_bytes(), b"reference")
            self.assertFalse((a[2] / player).exists())
            self.assertEqual((a[2] / extension).read_text(), config.replace(player, original, 2))
            self.assertEqual((b[2] / player).read_bytes(), b"player")
            self.assertEqual((b[2] / extension).read_text(), config)
            self.assertEqual((template / extension).read_text(), config)
            self.assertEqual((template / player).read_bytes(), b"staged")

    def test_waits_address_only_the_requested_display(self):
        for parent in ({"PATH": "/bin"}, {"DISPLAY": ":4", "PATH": "/bin"}):
            env = parent.copy()
            with self.subTest(parent=parent), patch.object(frames, "run") as run:
                run.return_value.returncode = 0
                run.return_value.stdout = "17\n"
                self.assertTrue(frames.wait_display(":203", env))
                self.assertEqual(frames.wait_window(":203", env, "Title"), "17")
                self.assertEqual([call.args[1] for call in run.call_args_list],
                                 [{"DISPLAY": ":203", "PATH": "/bin"}] * 2)
                self.assertEqual(env, parent)

    def test_skip_advances_timestamp_without_output(self):
        rows, media = sample(self.size)
        self.assertEqual(check_writes(rows, media, self.size), [["button"]])

    def test_decoded_counts_alone_are_insufficient(self):
        for problem in ("missing", "kind", "time", "stream", "reset", "summary"):
            rows, media = sample(self.size)
            if problem == "missing":
                rows.pop(2)
            elif problem == "kind":
                rows[2]["types"][0] = 3
            elif problem == "time":
                rows[2]["writes"][1][1] = 16
            elif problem == "stream":
                rows[2]["writes"][1][0] += 1
            elif problem == "reset":
                rows[5]["writes"][0][1] = 64
            elif problem == "summary":
                rows[6]["types"].pop()
            with self.subTest(problem=problem), self.assertRaises(ValueError):
                check_writes(rows, media, self.size)

    def test_live_sizes_read_the_current_trace(self):
        for size in ((914, 522), (1280, 1024)):
            rows, media = sample(size)
            _, skips = check_writes(rows, media, size, with_skips=True)
            self.assertEqual(skips, ((1,), (1,)))
            # Same packet count, but now the third submission is empty.
            rows[2]["types"][0], rows[3]["types"][0] = 3, 4
            rows[2]["writes"][1][0] = rows[3]["writes"][0][0] = 84
            _, changed = check_writes(rows, media, size, with_skips=True)
            self.assertEqual(changed, ((2,), (1,)))
            _, pinned_media = sample(self.size)
            with self.assertRaisesRegex(ValueError, "no output"):
                check_writes(rows, pinned_media, self.size)
            rows[3]["types"][0] = 3
            rows[3]["writes"][1][0] = rows[4]["writes"][0][0] = 126
            rows[4]["writes"][1][0] = 168
            media[0] = ("h264", *size, 4)
            self.assertEqual(check_writes(rows, media, size, with_skips=True)[1], ((), (1,)))

    def test_wrong_container_or_dimensions(self):
        for item in (("h264", 960, 640, 4), ("h264", 640, 480, 3), ("vp9", 960, 640, 3)):
            rows, media = sample(self.size)
            media[0] = item
            with self.subTest(item=item), self.assertRaises(ValueError):
                check_writes(rows, media, self.size)


if __name__ == "__main__":
    unittest.main()
