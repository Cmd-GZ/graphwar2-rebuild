#!/usr/bin/env python3
"""Exercise recovered album scripts on desktop Godot with in-memory singleton doubles.

Use a fresh source and client copy. Only the media host's OS name is substituted,
so PNG, MP4, root logging, the two node lookups and GDScript calls stay live.
Never writes to an actual media library or replaces the regular extension.
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
STAGING = REPO_ROOT / '.agent-work'
TARGET = STAGING / 'album-target'
LIB = 'libgw2_rebuild.so'


def prepare(work):
    env = dict(os.environ, CARGO_TARGET_DIR=str(TARGET))
    env.setdefault('CARGO_HOME', str(REPO_ROOT / '.reference/cargo-home'))
    for filename in ('Cargo.toml', 'Cargo.lock'):
        shutil.copyfile(ROOT / filename, work / filename)
    shutil.copytree(REPO_ROOT / 'src', work / 'src')
    (work / 'fixtures').symlink_to(ROOT / 'fixtures', target_is_directory=True)
    file = work / 'src/graphwar_root_node.rs'
    text = file.read_text()
    start = text.index('impl MediaPathHost for GraphwarRootNode {')
    end = text.index('impl MediaCaptureHost for GraphwarRootNode {', start)
    original = 'Os::singleton().get_name().to_string()'
    section = text[start:end]
    assert section.count(original) == 1
    section = section.replace(original, 'std::env::var("GW2_ALBUM_TEST_OS").unwrap()')
    file.write_text(text[:start] + section + text[end:])
    subprocess.run(['cargo', 'build', '--locked', '--offline', '--features', 'gdext-bindings', '--lib'],
                   cwd=work, env=env, check=True)
    client = work / 'client'
    shutil.copytree(REPO_ROOT / 'client', client, ignore=shutil.ignore_patterns(LIB, '*.dll', '*.dylib'))
    shutil.copyfile(TARGET / 'debug' / LIB, client / LIB)
    return client


def exercise(client):
    for platform in ('Android', 'iOS'):
        print(f'Testing {platform} publication via the Linux media host', flush=True)
        env = dict(os.environ, GW2_MEDIA_CLIENT=str(client), GW2_ALBUM_TEST_OS=platform,
                   GW2_TEST_NO_CODECS='0')
        subprocess.run(['bash', str(REPO_ROOT / 'client/tools/media_capture_check.sh')],
                       cwd=ROOT, check=True, timeout=120, env=env)


if __name__ == '__main__':
    argparse.ArgumentParser(description=__doc__).parse_args()
    STAGING.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=STAGING, prefix='album-scene-') as path:
        exercise(prepare(Path(path)))
