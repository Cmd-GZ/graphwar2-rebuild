"""Run the supplied Linux 2.0.60 library and the rebuild in one Godot version."""
from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import shutil
import socket
import tempfile

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
GAME = REPO_ROOT / '.reference/game'
GODOT = REPO_ROOT / '.reference/godot/Godot_v4.7.2-stable_linux.x86_64'
FILES = {
    'Graphwar.pck': '24fe9ec5c61415eb1ddcd3441c47bea84739a6a916e18817d660b1d54d9bbe7a',
    'libgraphwarrust.so': '9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187',
}


def isolated_home(directory):
    directory.mkdir()
    env = dict(os.environ, HOME=str(directory), GODOT_SILENCE_ROOT_WARNING='1',
               GW2_BROKER_ADDR='off')
    for key in ('DATA', 'CONFIG', 'CACHE'):
        env[f'XDG_{key}_HOME'] = str(directory / key)
    return env


@contextmanager
def pair(client=REPO_ROOT / 'client'):
    if not __debug__ or {n for _, n in socket.if_nameindex()} != {'lo'}:
        raise SystemExit('Use a private loopback-only network namespace and enable assertions.')
    staging = REPO_ROOT / '.agent-work'
    staging.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=staging, prefix='godot-pair-') as location:
        work = Path(location)
        engine = work / 'Graphwar.x86_64'
        shutil.copy(GODOT, engine)
        for filename, digest in FILES.items():
            local = Path(shutil.copy(GAME / filename, work / filename))
            assert sha256(local.read_bytes()).hexdigest() == digest, filename
        yield work, [engine, '--main-pack', work / 'Graphwar.pck'], [GODOT, '--path', client.resolve()]
