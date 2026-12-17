#!/usr/bin/env python3
"""Offline check of the four author plugin files linked in docs/19 §9.

This verifies public API correspondence, not an installed plugin or exact
release revision. Save each linked raw file under .reference/plugins/SHA/.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
ANDROID = '40da25b0e4150be2c15ce97b303f4da4501d7fbb'
IOS = 'f386a0b4b735d1d2b2201b3dfcf4f8f8903fffc8'


def pinned(rev, name, digest):
    path = REPO_ROOT / '.reference/plugins' / rev / name
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError('plugin source hash differs: ' + str(path))
    return raw.decode()


def check_holder(node, singleton, methods):
    filename = node + '.gd'
    scene = (ROOT / 'recovered-src/main.tscn').read_bytes()
    assert (REPO_ROOT / 'client/scenes/main.tscn').read_bytes() == scene
    resource, = re.findall(r'\[ext_resource type="Script" path="res://' + re.escape(filename)
                           + r'" id="([^"]+)"\]', scene.decode())
    block = scene.decode().split(f'[node name="{node}" type="Control" parent="."]\n')[1].split('\n\n')[0]
    assert f'script = ExtResource("{resource}")' in block
    gd = (ROOT / 'recovered-src' / filename).read_bytes()
    assert (REPO_ROOT / 'client/src/views' / filename).read_bytes() == gd
    source = gd.decode()
    assert f'Engine.has_singleton("{singleton}")' in source
    var, = re.findall(r'(\w+) = Engine\.get_singleton\("' + singleton + r'"\)', source)
    for kind, method in zip(('image', 'video'), methods):
        body = source.split(f'func publish_{kind}_to_album({kind}_path: String):\n')[1].split('\nfunc ')[0]
        assert f'if {var} != null:' in body and f'{var}.{method}({kind}_path)' in body


def check():
    gradle = pinned(ANDROID, 'build.gradle.kts', '95873d1a8d7c213e3b36ead82a2cdbe3d40176df19c1599bc58fe8e8dba3c9b4')
    kotlin = pinned(ANDROID, 'GodotAndroidPlugin.kt', '1ac1f08592cf9ea049899bd763ce63843b0193133d726bd41cc4a744170c8c5f')
    singleton, = re.findall(r'val pluginName = "(\w+)"', gradle)
    assert 'GODOT_PLUGIN_NAME' in gradle and 'getPluginName() = BuildConfig.GODOT_PLUGIN_NAME' in kotlin
    methods = ('publishImageToGallery', 'publishVideoToGallery')
    for method in methods:
        assert re.search(r'@UsedByGodot\s+fun ' + method + r'\(\w+: String\)', kotlin)
    check_holder('Android_mediastore_holder', singleton, methods)

    cpp = pinned(IOS, 'album_ios_module.cpp', 'b835950f8a9185dd3f0bfd36051d3b1de682bd23c910cefb1ca252d6910a9e0a')
    objc = pinned(IOS, 'album_ios.mm', '94b42d5a9fc39dcd209d407ad25f18e32eb5f12b4eb6e87f9e48c9965389239d')
    singleton, = re.findall(r'add_singleton\(Engine::Singleton\("(\w+)", album_ios\)\)', cpp)
    methods = ('publish_image_to_album', 'publish_video_to_album')
    for method in methods:
        assert f'ClassDB::bind_method(D_METHOD("{method}"), &AlbumIOS::{method})' in objc
    check_holder('IOS_album_holder', singleton, methods)
    print('2 scene holders, 2 singletons, 4 method bindings, 4 pinned plugin files')


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--check', required=True, action='store_true')
    ap.parse_args()
    if not __debug__:
        raise RuntimeError('requires assertions')
    check()
