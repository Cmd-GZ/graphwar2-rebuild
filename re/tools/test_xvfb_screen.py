"""Exercise the flag negotiation without an X server or a running desktop."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xvfb_screen


class ScreenGeometry(unittest.TestCase):
    def test_screen_and_output(self):
        for hint, extra in (
            ('-screen scrn WxHxD', []),
            ('-crtcs n', []),
            ('-crtcs n[@WxH]    optional size', ['-crtcs', '1@1920x1160']),
        ):
            with self.subTest(hint=hint), patch.object(subprocess, 'run') as help_call:
                xvfb_screen._has_crtc_size.cache_clear()
                self.addCleanup(xvfb_screen._has_crtc_size.cache_clear)
                help_call.return_value.stdout = hint.encode()
                self.assertEqual(xvfb_screen.screen_args(), ['-screen', '0', '1920x1160x24', *extra])
                self.assertEqual(xvfb_screen.screen_args(1280, 720)[2], '1280x720x24')
                help_call.assert_called_once()

    @unittest.skipUnless(os.name == 'posix' and shutil.which('bash'), 'shell wrapper requires Bash')
    def test_client_uses_the_same_geometry(self):
        wrapper = Path(__file__).resolve().parents[2] / 'client/tools/xvfb.sh'
        with tempfile.TemporaryDirectory() as tmp:
            for name, content in (
                ('Xvfb', 'echo "$HINT" >&2\nexit 1'),
                ('xvfb-run', 'printf "%s\\n" "$@"'),
            ):
                path = Path(tmp) / name
                path.write_text('#!/bin/sh\n' + content + '\n')
                path.chmod(0o700)
            for hint in ('-screen scrn WxHxD', '-crtcs n', '-crtcs n[@WxH]'):
                env = dict(os.environ, PATH=tmp + os.pathsep + os.environ['PATH'], HINT=hint)
                with self.subTest(hint=hint), patch.dict(os.environ, env):
                    xvfb_screen._has_crtc_size.cache_clear()
                    self.addCleanup(xvfb_screen._has_crtc_size.cache_clear)
                    flags = xvfb_screen.screen_args(1280, 720)
                    out = subprocess.check_output(
                        ['bash', str(wrapper), '1280x720', 'godot', '--path', 'a b'], text=True)
                    self.assertEqual(out.splitlines(),
                                     ['-a', '-s', ' '.join(flags[:3] + ['-nolisten', 'tcp'] + flags[3:]),
                                      'godot', '--path', 'a b'])


if __name__ == '__main__':
    unittest.main()
