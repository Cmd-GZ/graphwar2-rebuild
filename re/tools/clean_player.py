#!/usr/bin/env python3
"""Export the committed desktop player or build it offline without the research tree."""

from __future__ import annotations

import argparse
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tarfile
import tempfile

from check_player_export import check_export
from player_readmes import export_readmes
from check_player_build_isolation import (
    DESKTOP_TARGETS,
    REPO_ROOT,
    check_binary,
    check_player_dep_info,
    direct_player_inputs,
)

# Public source inputs only. Never copy assets, a checkout's untracked files,
# the package supplied by the tester, or a previously compiled extension.
INPUTS = (
    ".gitattributes",
    ".gitignore",
    "Cargo.toml",
    "Cargo.lock",
    "README.md",
    "build.cmd",
    "build.sh",
    "play.cmd",
    "rsc/MANIFEST.tsv",
    "src",
    "client",
    "compat",
    "build_support",
)


def project_cargo(root: Path) -> None:
    """Select the player package without running Cargo or resolving dependencies."""
    from client_toolchain import player_manifest

    path = unlinked(root / "Cargo.toml")
    manifest = player_manifest(path.read_bytes().decode("utf-8"))
    for old, new in (
        ('default = ["video-codecs"]', 'default = ["player-build"]'),
        ('player-build = ["gdext-bindings"]', 'player-build = ["gdext-bindings", "standalone"]\nstandalone = []'),
    ):
        if manifest.splitlines().count(old) != 1 or manifest.count(old) != 1:
            raise ValueError(f"unexpected workspace features, expected {old}")
        manifest = manifest.replace(old, new)

    # The sole removed workspace member has no private dependencies. Keep
    # every third-party entry byte-for-byte, including source and checksum.
    lock = unlinked(root / "Cargo.lock")
    header, *entries = lock.read_bytes().split(b"[[package]]\n")
    retained = [p for p in entries if not p.startswith(b'name = "gw2-re"\n')]
    if len(entries) != len(retained) + 1 or not any(p.startswith(b'name = "gw2-rebuild"\n') for p in retained):
        raise ValueError("unexpected workspace packages in Cargo.lock")
    path.write_bytes(manifest.encode("utf-8"))
    lock.write_bytes(b"[[package]]\n".join([header, *retained]))


def export_player(destination: Path, *, commit: str | None = None) -> str:
    """Use the committed files, even when the checkout contains local builds."""

    def git(*args):
        return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=REPO_ROOT)

    if commit is None:
        commit = git("rev-parse", "--verify", "HEAD^{commit}").decode("ascii").strip()
    elif (not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit)
          or git("cat-file", "-t", commit).strip() != b"commit"):
        raise ValueError("a full commit ID is required")
    archive = git(
        "-c", "core.autocrlf=false", "-c", "core.eol=lf", "-c", "tar.umask=0002",
        "archive", "--format=tar", commit, "--", *INPUTS,
    )
    destination.mkdir()
    with tarfile.open(fileobj=BytesIO(archive)) as tar:
        # A Windows checkout without symlink privileges contains the link
        # targets as plain text. The build entry already handles this form.
        for member in tar:
            if member.issym() and os.name == "nt":
                safe = tarfile.data_filter(member, str(destination))
                (destination / safe.name).write_text(safe.linkname, encoding="utf-8")
            else:
                tar.extract(member, destination, filter="data")
    project_cargo(destination)
    export_readmes(destination)
    check_tree(destination)
    counts = check_export(REPO_ROOT, commit, destination)
    print(f"Checked {commit} against Git objects: {counts}", flush=True)
    return commit


def check_tree(root: Path):
    for name in INPUTS:
        if not (root / name).exists():
            raise ValueError(f"missing player input {name}")
    for name in (
        "re",
        ".git",
        ".reference",
        ".gw2-build",
        "target",
        "client/assets",
        "client/sounds",
        "client/.godot",
        "client/libgw2_rebuild.so",
        "client/libgw2_rebuild.dylib",
        "client/gw2_rebuild.dll",
    ):
        if os.path.lexists(root / name):
            raise ValueError(f"unexpected input in clean player tree: {name}")
    for alias in root.rglob("*"):
        if alias.is_symlink() and not alias.resolve(strict=True).is_relative_to(
            root.resolve()
        ):
            raise ValueError(f"external source link: {alias}")


def make_test_font(path: Path):
    """Draw tiny synthetic glyphs. Only this CI check needs fontTools."""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    font = FontBuilder(1000, isTTF=True)
    font.font.recalcTimestamp = False
    font.font["head"].created = font.font["head"].modified = 3_800_000_000
    outline = TTGlyphPen(None)
    outline.moveTo((50, 0))
    outline.lineTo((50, 700))
    outline.lineTo((550, 700))
    outline.lineTo((550, 0))
    outline.closePath()
    block = outline.glyph()
    glyphs = {".notdef": block, "space": TTGlyphPen(None).glyph(), "box": block}
    font.setupGlyphOrder(list(glyphs))
    font.setupCharacterMap({32: "space", **dict.fromkeys(range(33, 127), "box")})
    font.setupGlyf(glyphs)
    font.setupHorizontalMetrics(
        {name: (600, 0 if name == "space" else 50) for name in glyphs}
    )
    font.setupHorizontalHeader(ascent=800, descent=-200)
    font.setupNameTable(
        {
            "familyName": "CI Boxes",
            "styleName": "Regular",
            "fullName": "CI Boxes Regular",
            "psName": "CIBoxes-Regular",
        }
    )
    font.setupOS2(
        sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200
    )
    font.setupPost()
    font.save(str(path))


def unlinked(path: Path) -> Path:
    """Only follow real directories and files inside the fresh build."""
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        raise ValueError(f"unexpected build link: {path}")
    return path


def verify_placeholders(assets: Path):
    """Check the input mode in addition to the builder's manifest validation."""
    marker = json.loads(
        unlinked(assets / "ASSET_PACK.json").read_text(encoding="utf-8")
    )
    if (
        marker["mode"] != "placeholder"
        or marker["base"] is not None
        or marker["overlays"] != []
        or marker["fill_missing"] is not True
        or marker["counts"]
        != {
            "textures": 142,
            "fonts": 2,
            "resources": 1,
            "sounds": 6,
            "placeholders": 148,
        }
    ):
        raise ValueError("expected a purely synthetic asset pack")
    rows = (
        unlinked(assets / "MANIFEST.tsv").read_text(encoding="utf-8").splitlines()[1:]
    )
    fonts = [
        row.split("\t")[0] for row in rows if row.split("\t")[1].endswith(".fontdata")
    ]
    if fonts != ["placeholder:system-font:CIBoxes.ttf"] * 2:
        raise ValueError("expected both fonts to use the generated CI glyphs")


def verify_imported_audio(client: Path):
    """Check the clean project's runtime copies and the actual import outputs."""
    from client_assets import verify_sounds

    verify_sounds(client)
    sounds = unlinked(client / "sounds")
    imported = unlinked(unlinked(client / ".godot") / "imported")
    effects = {"explosion", "squash", "spark", "pop", "unpop"}
    if {f.stem for f in sounds.glob("*.mp3")} != effects:
        raise ValueError("unexpected runtime sound slots")
    for name in effects:
        resource = f"{name}.mp3"
        meta = unlinked(sounds / (resource + ".import")).read_text(encoding="utf-8").splitlines()
        caches = list(imported.glob(f"{resource}-*.mp3str"))
        if (len(caches) != 1 or f'path="res://.godot/imported/{caches[0].name}"' not in meta
                or f'source_file="res://sounds/{resource}"' not in meta):
            raise ValueError(f"missing or duplicate audio import: {resource}")
        with unlinked(caches[0]).open("rb") as file:
            if file.read(4) != b"RSRC":
                raise ValueError(f"invalid imported audio: {resource}")


def verify_build(
    root: Path,
    *,
    windows: bool,
    video: bool,
    placeholder: bool = False,
    macos: bool = False,
):
    if windows and macos:
        raise ValueError("conflicting platform selections")
    work = unlinked(root / ".gw2-build")
    client = unlinked(work / "client")
    if os.path.lexists(root / "re") or list(work.glob("player-*")):
        raise ValueError("research member or leftover build staging tree")
    expected = "asset-pack-v1" if placeholder else "2.0.60"
    if unlinked(client / ".gw2-ready").read_text(encoding="ascii").splitlines() != [expected, "sounds-v1"]:
        raise ValueError(f"expected {expected} resources")
    verify_imported_audio(client)
    if placeholder:
        verify_placeholders(unlinked(client / "assets"))
    if (
        "GW2_CLIENT_READY"
        not in unlinked(work / "smoke.log")
        .read_text(encoding="utf-8", errors="replace")
        .splitlines()
    ):
        raise ValueError("missing Godot smoke result")
    name = "gw2_rebuild.dll" if windows else "libgw2_rebuild.so"
    if macos:
        name = "libgw2_rebuild.dylib"
    libraries = []
    for directory in unlinked(work / "target").glob("*"):
        if unlinked(directory).is_dir():
            release = unlinked(directory / "release")
            candidate = unlinked(release / name)
            if candidate.is_file():
                libraries.append(candidate)
    if len(libraries) != 1:
        raise ValueError(f"expected one fresh release library, found {len(libraries)}")
    library = libraries[0]
    target = library.parent.parent.name
    if macos:
        if DESKTOP_TARGETS.get(target) != ("Darwin", platform.machine().lower(), name):
            raise ValueError(f"expected a native macOS release target, found {target}")
    elif windows:
        if target not in ("x86_64-pc-windows-msvc", "x86_64-pc-windows-gnu"):
            raise ValueError(f"expected a Windows x64 target, found {target}")
    elif target != "x86_64-unknown-linux-gnu":
        raise ValueError(f"expected a Linux x86-64 target, found {target}")
    # Both Windows toolchains produce PE32+ for the same processor.
    check_binary(library, "x86_64-pc-windows-msvc" if windows else target)
    binary = library.read_bytes()
    if not binary or unlinked(client / name).read_bytes() != binary:
        raise ValueError("installed client does not contain the newly built extension")
    files = direct_player_inputs(root.resolve(), library)
    errors = check_player_dep_info(
        files, windows=windows, macos=macos, video_codecs=video
    )
    if errors:
        raise ValueError("\n".join(errors))
    counts = {
        key: sum(p.startswith(key + "/") for p in files)
        for key in ("src", "compat", "re")
    }
    print(
        f"{target}/{name} sha256={hashlib.sha256(binary).hexdigest()} "
        f"inputs={counts} GW2_CLIENT_READY"
    )
    return counts


def check_player(package: Path | None, godot: Path, video: bool):
    """Run the real offline entry from a pristine copy, using no previous target."""
    if package is not None:
        package = package.resolve(strict=True)
    godot = godot.resolve(strict=True)
    if sys.platform == "darwin" and godot.is_dir() and godot.suffix.lower() == ".app":
        godot = (godot / "Contents/MacOS/Godot").resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="gw2-clean-") as directory:
        # On macOS /var can be an alias for /private/var. Use the same spelling
        # for the exported workspace and the paths in Cargo's dep-info.
        scratch = Path(directory).resolve(strict=True)
        root = scratch / "source"
        print(f"Testing {export_player(root)} without re/ (video={video})", flush=True)
        inputs = {
            name: (root / name).read_bytes() for name in ("Cargo.toml", "Cargo.lock")
        }
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("GW2_") or k in ("GW2_GITHUB", "GW2_RUST")
        }
        for key in (
            "PYTHONPATH",
            "PYTHONHOME",
            "BASH_ENV",
            "CARGO_TARGET_DIR",
            "CARGO_BUILD_TARGET_DIR",
            "CARGO_BUILD_BUILD_DIR",
            "RUSTC_WRAPPER",
            "RUSTC_WORKSPACE_WRAPPER",
        ):
            env.pop(key, None)
        # Keep the offline compiler and dependency caches when moving HOME.
        # Godot on macOS also uses ~/Library, independently of the XDG paths.
        for key, folder in (("CARGO_HOME", ".cargo"), ("RUSTUP_HOME", ".rustup")):
            cache = (
                Path(env[key]).expanduser() if env.get(key) else Path.home() / folder
            )
            env[key] = str(cache.absolute())
        home = scratch / "home"
        home.mkdir()
        env.update(
            HOME=str(home),
            USERPROFILE=str(home),
            CFFIXED_USER_HOME=str(home),
            CARGO_NET_OFFLINE="true",
            GODOT=str(godot),
            GW2_BROKER_ADDR="off",
            GW2_PCK=str(package or scratch / "disabled.pck"),
            GW2_PYTHON=sys.executable,
            PYTHONNOUSERSITE="1",
            PYTHONDONTWRITEBYTECODE="1",
        )
        for key in (
            "XDG_CACHE_HOME",
            "XDG_CONFIG_HOME",
            "XDG_DATA_HOME",
            "XDG_STATE_HOME",
            "APPDATA",
            "LOCALAPPDATA",
        ):
            path = scratch / key.lower()
            path.mkdir()
            env[key] = str(path)
        windows = sys.platform == "win32"
        command = [str(root / "build.cmd")] if windows else ["bash", "build.sh"]
        if package is None:
            font = scratch / "CIBoxes.ttf"
            make_test_font(font)
            command += ["--fill-missing", "--fallback-font", str(font)]
        else:
            command.append(str(package))
        command += ["--godot", str(godot), "--offline", "--build-only"]
        if video:
            command.append("--video-codecs")
        subprocess.run(command, cwd=root, env=env, check=True)
        work = unlinked(root / ".gw2-build")
        client = unlinked(work / "client")
        assets = unlinked(client / "assets")
        validate = [
            sys.executable,
            "-X",
            "utf8",
            "build_support/extract_assets.py",
            "--check",
            "--out",
            str(assets),
        ]
        if package is not None:
            validate.append("--strict-original")
        subprocess.run(validate, cwd=root, env=env, check=True)
        for name, data in inputs.items():
            if unlinked(root / name).read_bytes() != data:
                raise ValueError(f"build modified {name}")
        verify_build(
            root,
            windows=windows,
            macos=sys.platform == "darwin",
            video=video,
            placeholder=package is None,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--export",
        type=Path,
        metavar="NEW_DIR",
        help="write only the player source files",
    )
    action.add_argument(
        "--check",
        type=Path,
        metavar="PACKAGE",
        help="test with a local PCK, EXE or ZIP",
    )
    action.add_argument(
        "--check-placeholder",
        action="store_true",
        help="test with entirely synthetic assets (requires fontTools)",
    )
    parser.add_argument(
        "--godot", type=Path, help="local Godot executable for either check"
    )
    parser.add_argument("--commit", help="full source commit ID for --export (default HEAD)")
    parser.add_argument("--video-codecs", action="store_true")
    args = parser.parse_args()
    if args.commit is not None and not args.export:
        parser.error("--commit requires --export")
    if args.export:
        if args.video_codecs or args.godot:
            parser.error("--godot and --video-codecs cannot be used with --export")
        print(f"Exported {export_player(args.export, commit=args.commit)} to {args.export}")
    else:
        if args.godot is None:
            parser.error("the selected check requires --godot")
        check_player(args.check, args.godot, args.video_codecs)


if __name__ == "__main__":
    main()
