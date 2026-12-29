#!/usr/bin/env python3
"""Exercise recovered album scripts on desktop Godot with in-memory singleton doubles.

Use a fresh source and client copy. Only the media host's OS name is substituted,
so PNG, MP4, root logging, the two node lookups and GDScript calls stay live.
Never writes to an actual media library or replaces the regular extension.
"""
import argparse
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
STAGING = REPO_ROOT / '.agent-work'
LIB = 'libgw2_rebuild.so'


def prepare(work):
    target = work / 'target'
    env = dict(os.environ, CARGO_TARGET_DIR=str(target))
    env.setdefault('CARGO_HOME', str(REPO_ROOT / '.reference/cargo-home'))
    for filename in ('Cargo.toml', 'Cargo.lock'):
        shutil.copyfile(REPO_ROOT / filename, work / filename)
    for directory in ('src', 'compat'):
        shutil.copytree(REPO_ROOT / directory, work / directory)
    (work / 're').symlink_to(ROOT, target_is_directory=True)
    file = work / 'src/graphwar_root_node.rs'
    text = file.read_text()
    # Root and frame-borrow builds keep the OS query in one shared media host.
    [host] = re.finditer(r'^impl MediaPathHost for (?:GraphwarRootNode|Rc<RefCell<GraphwarLogger>>) \{$',
                         text, re.M)
    start = host.start()
    end = text.index('\n}', host.end())
    original = 'Os::singleton().get_name().to_string()'
    section = text[start:end]
    if section.count(original) != 1:
        raise ValueError('Expected one OS query in MediaPathHost')
    section = section.replace(original, 'std::env::var("GW2_ALBUM_TEST_OS").unwrap()')
    file.write_text(text[:start] + section + text[end:])
    subprocess.run(['cargo', 'build', '--locked', '--offline', '--features', 'gdext-bindings', '--lib'],
                   cwd=work, env=env, check=True)
    client = work / 'client'
    shutil.copytree(REPO_ROOT / 'client', client, ignore=shutil.ignore_patterns(LIB, '*.dll', '*.dylib'))
    shutil.copyfile(target / 'debug' / LIB, client / LIB)
    return client


def verify(platform, log):
    delivered = [line for line in log.splitlines() if line.startswith('MEDIA_DELIVERED ')]
    expected = [f'MEDIA_DELIVERED {platform} {kind}' for kind in ('image', 'video', 'video')]
    if delivered != expected:
        raise RuntimeError(f'Unexpected deliveries for {platform}: {delivered}')
    if not re.search(r'^MEDIA_CAPTURE checks=[1-9][0-9]* failures=0$', log, re.M):
        raise RuntimeError(f'{platform}: missing successful scene result')
    for kind, count in (('clip', 5), ('summary', 90)):
        if f'DECODED {kind} h264,640,480,60/1,{count}' not in log.splitlines():
            raise RuntimeError(f'{platform}: missing {kind} decode result')


def exercise(client):
    godot = REPO_ROOT / '.reference/godot/Godot_v4.7.2-stable_linux.x86_64'
    for platform in ('Android', 'iOS'):
        print(f'Testing {platform} publication via the Linux media host', flush=True)
        env = dict(os.environ, GW2_MEDIA_CLIENT=str(client), GW2_ALBUM_TEST_OS=platform,
                   GW2_TEST_NO_CODECS='0', GODOT=os.environ.get('GODOT', str(godot)))
        run = subprocess.run(['bash', str(client / 'tools/media_capture_check.sh')],
                             cwd=REPO_ROOT, timeout=120, env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True)
        print(run.stdout, end='', flush=True)
        run.check_returncode()
        verify(platform, run.stdout)


if __name__ == '__main__':
    argparse.ArgumentParser(description=__doc__).parse_args()
    if not shutil.which('ffprobe'):
        raise SystemExit('ffprobe is required to check both recordings')
    STAGING.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=STAGING, prefix='album-scene-') as path:
        exercise(prepare(Path(path)))
