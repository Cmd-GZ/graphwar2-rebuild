#!/usr/bin/env python3
"""Export and inspect a local synthetic debug APK from a clean android_player.py build.

Run on Linux with only loopback enabled. No device is contacted. Keep the
generated debug key and both APKs private to the scratch directory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import socket
import struct
import subprocess
import sys
from zipfile import BadZipFile, ZipFile
import zlib

import android_player
from android_resources import alias_paths, inspect_resources
import check_android_apk as manifest
from check_player_build_isolation import require
from clean_player import (
    check_tree,
    make_test_font,
    verify_imported_audio,
    verify_placeholders,
)
from build_client import check_engine_output

GODOT = "8d106cbe6144c2dc7e881d61d2429c1a8a76e6b22ef48bd5e48dcf934953f71e"
TEMPLATES = "f298490b8d44d934be425a5a65a51bf15f422428b229a06a6e11d9ffea248011"
VERSION = "4.7.2.stable"
LINUX = android_player.LINUX
LIB = android_player.LIB
FLAG = "GW2_SMOKE_FLAGS broker=off crash=off"

# Import the build scripts in the exported source tree, not in the research checkout.
STAGE = """
from pathlib import Path
import sys
root = Path.cwd()
sys.path.insert(0, str(root / "build_support"))
import build_client as b
if b.ROOT != root:
    raise ValueError("unexpected player build root")
scene, font, godot = map(Path, sys.argv[1:])
b.stage_views(root / "client", scene)
b.asset_pack.stage_asset_pack(scene / "assets", pck_source=None, pack_source=None, overlays=[],
                              fill_missing=True, fallback_font=font, godot=godot)
b.verify_client(scene / "assets")
b.stage_sounds(scene)
"""

SETTINGS = """
[editor]
export/convert_text_resources_to_binary=false

[autoload]
SmokeProof="*res://smoke_proof.gd"

[editor_plugins]
enabled=PackedStringArray("res://addons/gw2_imports/plugin.cfg")
"""

PLUGIN = """[plugin]
name="Import metadata"
description="Preserve original resource names."
author="local"
version="1.0"
script="bootstrap.gd"
"""

PRESET = """[preset.0]
name="AndroidLocal"
platform="Android"
runnable=true
export_filter="all_resources"
include_filter="*.remap,*.import,*.ctex,*.fontdata,*.wav,*.res"
exclude_filter="addons/*,libgw2_rebuild.so,*.json,*.tsv,*.md"
script_export_mode=1

[preset.0.options]
gradle_build/use_gradle_build=false
architectures/armeabi-v7a=false
architectures/arm64-v8a=true
architectures/x86=false
architectures/x86_64=false
version/code=1
version/name="1.0"
package/unique_name="org.gw2rebuild.smoke"
package/name="GW2 Local Smoke"
package/signed=true
launcher_icons/adaptive_monochrome_432x432="res://test_icon.png"
permissions/internet={internet}
permissions/access_network_state=false
permissions/access_wifi_state=false
permissions/record_audio=false
permissions/read_external_storage=false
permissions/write_external_storage=false
user_data_backup/allow_user_data_backup=false
"""


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def environment(out, sdk, java):
    home = out / "home"
    for d in (home, out / "tmp", out / "data", out / "config", out / "cache"):
        d.mkdir(mode=0o700)
    # In particular, do not inherit a user's keystore or signing settings.
    return {
        "HOME": str(home),
        "XDG_DATA_HOME": str(out / "data"),
        "XDG_CONFIG_HOME": str(out / "config"),
        "XDG_CACHE_HOME": str(out / "cache"),
        "TMPDIR": str(out / "tmp"),
        "JAVA_HOME": str(java),
        "ANDROID_HOME": str(sdk),
        "ANDROID_SDK_ROOT": str(sdk),
        "PATH": f"{java}/bin:{sdk}/build-tools/36.1.0:{sdk}/platform-tools:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "GODOT_SILENCE_ROOT_WARNING": "1",
        "GW2_PCK": str(out / "unused.pck"),
        "GW2_BROKER_ADDR": "off",
        "GW2_CRASH_REPORTS": "off",
    }


def templates(folder, archive):
    require(sha256(archive) == TEMPLATES, "expected Godot 4.7.2 stable templates")
    folder.mkdir(parents=True)
    with ZipFile(archive) as tpz:
        for name in ("version.txt", "android_debug.apk", "android_release.apk"):
            (folder / name).write_bytes(tpz.read("templates/" + name))
    require((folder / "version.txt").read_text().strip() == VERSION, "template version")


def libraries(build, *, video_codecs=False):
    root, target = build / "src", build / "target"
    android_player.verify(root, target, video_codecs=video_codecs)
    android_player.verify_host(root, target, video_codecs=video_codecs)
    android = target / android_player.ANDROID / "release" / LIB
    host = target / LINUX / "release" / LIB
    return host, android


def icon(file):
    def chunk(tag, payload):
        return (
            struct.pack(">I", len(payload))
            + tag
            + payload
            + struct.pack(">I", zlib.crc32(tag + payload))
        )

    edge = 432
    empty, block = b"\0" * 4, b"\xff" * 4
    row = empty * 108 + block * 216 + empty * 108
    margin = (b"\0" + empty * edge) * 108
    pixels = margin + (b"\0" + row) * 216 + margin
    header = struct.pack(">2I5B", edge, edge, 8, 6, 0, 0, 0)
    file.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(pixels))
        + chunk(b"IEND", b"")
    )


def stage(root, out, env, engine, host, android, *, clip=False):
    scene = out / "scene"
    scene.mkdir()
    font = out / "CIBoxes.ttf"
    make_test_font(font)
    subprocess.run(
        [sys.executable, "-IB", "-c", STAGE, scene, font, engine],
        cwd=root,
        env=env,
        check=True,
        timeout=240,
    )
    verify_placeholders(scene / "assets")
    shutil.copyfile(host, scene / LIB)
    dest = scene / "android" / manifest.ABI
    dest.mkdir(parents=True)
    shutil.copyfile(android, dest / LIB)
    shutil.copyfile(root / "build_support/client_smoke.gd", scene / "smoke.gd")
    shutil.copyfile(Path(__file__).with_suffix(".gd"), scene / "smoke_proof.gd")
    settings = SETTINGS
    if clip:
        for script in ("android_clip.gd", "clip_mp4.gd"):
            shutil.copyfile(Path(__file__).with_name(script), scene / script)
        settings = settings.replace(
            "[autoload]", '[autoload]\nClipProof="*res://android_clip.gd"'
        )
    icon(scene / "test_icon.png")
    cfg = scene / "project.godot"
    data = cfg.read_text(encoding="utf-8")
    require(
        data.count("[application]") == 1 and "[autoload]" not in data,
        "unexpected project settings",
    )
    cfg.write_text(
        data.replace(
            "[application]", '[application]\nconfig/icon="res://test_icon.png"'
        )
        + settings,
        encoding="utf-8",
    )
    plugin = scene / "addons/gw2_imports"
    plugin.mkdir(parents=True)
    (plugin / "plugin.cfg").write_text(PLUGIN)
    names = ["res://" + name for name in sorted(alias_paths())]
    bootstrap = Path(__file__).with_name("android_export.gd").read_text()
    (plugin / "bootstrap.gd").write_text(
        bootstrap.replace("__IMPORTS__", json.dumps(names))
    )
    return scene


def check_registration(z, scene):
    registrations = "assets/.godot/extension_list.cfg"
    extension = "gw2rebuild.gdextension"
    require(
        registrations in z.namelist()
        and z.read(registrations).splitlines() == [f"res://{extension}".encode()]
        and "assets/" + extension in z.namelist()
        and z.read("assets/" + extension) == (scene / extension).read_bytes(),
        "missing or changed Godot extension registration",
    )


def check_clip_scripts(z):
    entries = z.namelist()
    require(entries.count("assets/project.binary") == 1, "expected one project configuration")
    config = z.read("assets/project.binary")
    require(
        config.count(b"autoload/ClipProof") == 1
        and config.count(b"*res://android_clip.gd") == 1,
        "missing or duplicate synthetic clip autoload",
    )
    for name in ("android_clip", "clip_mp4"):
        path = "assets/" + name + ".gdc"
        remap = "assets/" + name + ".gd.remap"
        require(
            entries.count(path) == 1 and z.getinfo(path).file_size > 0
            and entries.count(remap) == 1
            and z.read(remap) == f'[remap]\n\npath="res://{name}.gdc"\n'.encode(),
            "missing, duplicated or misdirected clip script " + path,
        )
    # The running probe also checks both the singleton and the holder.
    for entry in entries:
        if entry.endswith(".dex"):
            require(
                b"GodotAndroidMediaStorePlugin" not in z.read(entry),
                "gallery plugin marker in " + entry,
            )


def packed_libraries(apk, template, libraries, *, video_codecs):
    # Godot already ships libc++ in the ordinary template. Its presence alone
    # says nothing about the player extension's own DT_NEEDED entries.
    expected = {
        manifest.ENGINE,
        manifest.EXTENSION,
        f"lib/{manifest.ABI}/libc++_shared.so",
    }
    require(sorted(libraries) == sorted(expected), "unexpected libraries")
    alignments = {}
    for name in sorted(expected):
        data = apk.read(name)
        if name == manifest.EXTENSION:
            image = android_player.android_image(data, video_codecs=video_codecs)
            alignments[name] = image.alignments
        else:
            require(data == template.read(name), f"changed template library {name}")
            alignments[name] = android_player.android_alignments(data)
    return alignments


def inspect(apk, scene, digest, env, internet, *, video_codecs=False):
    def command(*args):
        return subprocess.run(
            args,
            check=True,
            cwd=apk.parent,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            timeout=90,
        ).stdout

    signing = command("apksigner", "verify", "--verbose", apk)
    require("Verifies" in signing, "APK verification incomplete")
    command("zipalign", "-c", "-P", "16", "4", apk)
    tree = command("aapt2", "dump", "xmltree", apk, "--file", "AndroidManifest.xml")
    result = manifest.inspect(apk, digest, 1, "1.0", tree=tree, internet=internet)
    (apk.with_suffix(".xmltree")).write_text(tree)
    (apk.with_suffix(".signing")).write_text(signing)
    with ZipFile(apk) as z:
        check_registration(z, scene)
        doc = manifest.manifest(z.read("AndroidManifest.xml"))
        (sdk,) = doc.findall("uses-sdk")
        result["min_sdk"] = sdk.get("android:minSdkVersion")
        result["target_sdk"] = sdk.get("android:targetSdkVersion")
        require(
            (result["min_sdk"], result["target_sdk"]) == (24, 36),
            "unexpected template SDKs",
        )
        # The exporter writes the themed XML under the ordinary icon name.
        # aapt2 can still warn that the template's second path is unused.
        icon = "res/mipmap-anydpi-v26/"
        template = (
            Path(env["XDG_DATA_HOME"])
            / "godot/export_templates"
            / VERSION
            / "android_debug.apk"
        )
        with ZipFile(template) as tpz:
            require(
                doc.find("application").get("android:icon") == ("resource", 0x7F0A0000)
                and z.read(icon + "icon.xml") == tpz.read(icon + "themed_icon.xml"),
                "icon reference or monochrome variant changed",
            )
            result["alignments"] = packed_libraries(
                z, tpz, result["libraries"], video_codecs=video_codecs
            )
        result["resources"] = inspect_resources(z, scene)
    result.update(signature="verified", zipalign="16 KiB", sha256=sha256(apk))
    return result


def compare(left, right):
    """Compare every file except signatures, allowing only INTERNET in the manifest."""
    allowed = {
        "AndroidManifest.xml",
        "META-INF/MANIFEST.MF",
        "META-INF/ANDROIDD.SF",
        "META-INF/ANDROIDD.RSA",
    }
    with ZipFile(left) as a, ZipFile(right) as b:
        names = set(a.namelist())
        require(names == set(b.namelist()), "control entry set changed")
        delta = {n for n in names if a.read(n) != b.read(n)}
        require(
            "AndroidManifest.xml" in delta and delta <= allowed,
            f"control payload changed: {delta}",
        )
        online, offline = [
            manifest.manifest(z.read("AndroidManifest.xml")) for z in (a, b)
        ]
        manifest.permissions(online, True)
        manifest.permissions(offline, False)
        for child in online.findall("uses-permission"):
            if child.get("android:name") == manifest.INTERNET:
                online.remove(child)
        require(
            manifest.structure(online) == manifest.structure(offline),
            "manifest differs beyond INTERNET",
        )
        return sorted(delta)


def smoke(args):
    require(
        {s for _, s in socket.if_nameindex()} == {"lo"},
        "run in an isolated loopback namespace",
    )
    require(not args.clip or args.video_codecs, "--clip requires --video-codecs")
    engine = args.godot.resolve(strict=True)
    require(
        sha256(engine) == GODOT, "expected the Godot 4.7.2 stable Linux x86_64 editor"
    )
    build = args.build_dir.resolve(strict=True)
    out = args.out.absolute()
    require(not out.resolve().is_relative_to(build), "use a separate output directory")
    out.mkdir(mode=0o700)
    env = environment(
        out, args.sdk.resolve(strict=True), args.java_home.resolve(strict=True)
    )
    templates(out / "data/godot/export_templates" / VERSION, args.templates)
    host, android = libraries(build, video_codecs=args.video_codecs)
    digest = sha256(android)
    scene = stage(build / "src", out, env, engine, host, android, clip=args.clip)
    require(sha256(scene / LIB) == sha256(host), "staged host library changed")

    def run(name, *options):
        log = out / (name + ".log")
        with log.open("wb") as f:
            proc = subprocess.run(
                [engine, "--headless", "--path", scene, *options],
                stdout=f,
                stderr=subprocess.STDOUT,
                env=env,
                cwd=out,
                timeout=300,
            )
        text = log.read_text(encoding="utf-8", errors="replace")
        check_engine_output(name, log, proc.returncode, text)
        require(
            "GW2_SMOKE_FAILED" not in text and "panicked at" not in text,
            f"startup failed, see {log}",
        )
        return text

    run("import", "--import")
    verify_imported_audio(scene)
    log = run("host", "--resolution", "1920x1160", "--quit-after", "62")
    match = re.findall(r"^GW2_SMOKE_READY Linux x86_64 frame=\d+$", log, re.M)
    require(
        log.splitlines().count(FLAG) == 1
        and len(match) == 1
        and log.index(FLAG) < log.index(match[0]),
        "host readiness markers missing or repeated",
    )
    elf = android_player.android(android, video_codecs=args.video_codecs)
    report = dict(host=match[0], godot=VERSION, extension_api=elf.api, ndk=elf.ndk)
    if args.video_codecs:
        report.update(video_codecs=True, encoding="not run")
    for internet in [True, False] if args.with_control else [True]:
        name = "smoke" if internet else "without-internet"
        (scene / "export_presets.cfg").write_text(
            PRESET.format(internet=str(internet).lower())
        )
        apk = out / f"{name}.apk"
        log = run("export-" + name, "--export-debug", "AndroidLocal", apk)
        marker = f"Exported import aliases {len(alias_paths())}"
        require(log.splitlines().count(marker) == 1, "import aliases not exported")
        report[name] = inspect(
            apk, scene, digest, env, internet, video_codecs=args.video_codecs
        )
        if args.clip:
            with ZipFile(apk) as z:
                check_clip_scripts(z)
            report[name]["clip_probe"] = "staged, not run"
    if args.with_control:
        report["differences"] = compare(out / "smoke.apk", out / "without-internet.apk")
    check_tree(build / "src")
    (out / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("build-dir", "out", "godot", "templates", "sdk", "java-home"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument(
        "--video-codecs",
        action="store_true",
        help="require both extensions from an android_player.py --video-codecs build",
    )
    parser.add_argument(
        "--clip",
        action="store_true",
        help="include an Android-only, app-scoped synthetic replay export check",
    )
    parser.add_argument(
        "--with-control",
        action="store_true",
        help="also export and compare a negative control without INTERNET",
    )
    try:
        smoke(parser.parse_args())
    except (
        BadZipFile,
        OSError,
        RuntimeError,
        ValueError,
        subprocess.SubprocessError,
    ) as e:
        parser.exit(1, f"Android smoke export failed: {e}\n")
