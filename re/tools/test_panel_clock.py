"""Guard the panel probes against dropping repeated command-line inputs."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import unittest
from unittest.mock import call, patch

import panel_clock as timer
import panel_refresh_clock as refresh


class PanelInputs(unittest.TestCase):
    a, b, c = (Path(name) for name in ("first", "second", "third"))

    def test_clock_every_player_gets_its_own_comparison(self):
        for flag, klass, previous in (
            ("--player", timer.PlayerPanel, False),
            ("--legacy-player", timer.LegacyPanel, False),
            ("--previous", timer.PlayerPanel, True),
        ):
            paths = [self.a, self.b, self.c]
            cli = ["timer", "--check", "--negative"]
            for path in paths:
                cli.extend([flag, str(path)])
            with (
                self.subTest(flag=flag),
                patch("sys.argv", cli),
                patch.object(
                    timer, "player_elf_machines", return_value=dict.fromkeys(paths, 62)
                ) as elf,
                patch.object(timer, "run") as run,
                redirect_stdout(StringIO()),
            ):
                timer.main()
                elf.assert_called_once_with(paths)
                self.assertEqual(
                    run.call_args_list, [call(p, klass, previous, True) for p in paths]
                )

    def test_refresh_mixed_repeat_and_list(self):
        for flag, klass in (
            ("--player", timer.PlayerPanel),
            ("--legacy-player", timer.LegacyPanel),
        ):
            paths = [self.a, self.b, self.c]
            cli = ["refresh", "--check", flag, str(self.a), str(self.b), flag, str(self.c)]
            with (
                self.subTest(flag=flag),
                patch("sys.argv", cli),
                patch.object(
                    refresh, "player_elf_machines", return_value=dict.fromkeys(paths, 62)
                ) as elf,
                patch.object(refresh, "capture", return_value=[]) as capture,
                redirect_stdout(StringIO()),
            ):
                refresh.main()
                elf.assert_called_once_with(paths)
                self.assertEqual(capture.call_args_list, [call(), *(call(p, klass) for p in paths)])

    def test_wrong_first_image_cannot_hide_behind_a_valid_last_one(self):
        for module, fn in ((timer, "run"), (refresh, "capture")):
            cli = ["probe", "--check", "--player", str(self.a), "--player", str(self.b)]
            with (
                self.subTest(probe=fn),
                patch("sys.argv", cli),
                patch.object(module, "player_elf_machines", return_value={self.a: 183, self.b: 62}),
                patch.object(module, fn) as visit,
                redirect_stdout(StringIO()),
                redirect_stderr(StringIO()),
                self.assertRaises((AssertionError, SystemExit)),
            ):
                module.main()
            visit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
