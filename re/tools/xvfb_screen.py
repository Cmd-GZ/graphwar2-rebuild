"""Keep Xvfb's framebuffer and its RandR output at the same size."""

from functools import lru_cache
import os
import subprocess


@lru_cache(maxsize=1)
def _has_crtc_size():
    # Older Xvfb releases use -screen for both and do not accept -crtcs.
    help_text = subprocess.run(
        ['Xvfb', '-help'], env={**os.environ, 'LC_ALL': 'C'},
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=5,
    ).stdout
    return any(b'@WxH' in line for line in help_text.splitlines() if line.lstrip().startswith(b'-crtcs '))


def screen_args(width=1920, height=1160):
    size = f'{width:d}x{height:d}'
    args = ['-screen', '0', size + 'x24']
    if _has_crtc_size():
        args.extend(['-crtcs', '1@' + size])
    return args
