#!/usr/bin/env python3
"""Export the committed desktop player or build it offline without the research tree."""

from __future__ import annotations

import argparse
import hashlib
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

from check_player_build_isolation import (
    REPO_ROOT,
    check_player_dep_info,
    parse_dep_info_files,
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


def export_player(destination: Path) -> str:
    """Use the committed files, even when the checkout contains local builds."""

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=REPO_ROOT)

    commit = git("rev-parse", "--verify", "HEAD^{commit}").decode("ascii").strip()
    archive = git("archive", "--format=tar", commit, "--", *INPUTS)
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
    check_tree(destination)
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
        "client/.godot",
        "client/libgw2_rebuild.so",
        "client/gw2_rebuild.dll",
    ):
        if os.path.lexists(root / name):
            raise ValueError(f"unexpected input in clean player tree: {name}")
    for alias in (root / "client").rglob("*"):
        if alias.is_symlink() and not alias.resolve(strict=True).is_relative_to(
            root.resolve()
        ):
            raise ValueError(f"external source link: {alias}")


def verify_build(root: Path, *, windows: bool, video: bool):
    work = root / ".gw2-build"
    if os.path.lexists(root / "re") or list(work.glob("player-*")):
        raise ValueError("research member or leftover build staging tree")
    if (work / "client/.gw2-ready").read_text(encoding="ascii").strip() != "2.0.60":
        raise ValueError("expected the supplied 2.0.60 resources")
    if (
        "GW2_CLIENT_READY"
        not in (work / "smoke.log")
        .read_text(encoding="utf-8", errors="replace")
        .splitlines()
    ):
        raise ValueError("missing Godot smoke result")
    name = "gw2_rebuild.dll" if windows else "libgw2_rebuild.so"
    libraries = list((work / "target").glob(f"*/release/{name}"))
    if len(libraries) != 1:
        raise ValueError(f"expected one fresh release library, found {len(libraries)}")
    library = libraries[0]
    binary = library.read_bytes()
    if not binary or (work / "client" / name).read_bytes() != binary:
        raise ValueError("installed client does not contain the newly built extension")
    files = parse_dep_info_files(
        library.with_suffix(".d").read_text(encoding="utf-8"),
        root.resolve(),
        require_staging=True,
    )
    errors = check_player_dep_info(files, windows=windows, video_codecs=video)
    if errors:
        raise ValueError("\n".join(errors))
    counts = {
        key: sum(p.startswith(key + "/") for p in files)
        for key in ("src", "compat", "re")
    }
    print(
        f"{name} sha256={hashlib.sha256(binary).hexdigest()} inputs={counts} GW2_CLIENT_READY"
    )
    return counts


def check_player(package: Path, godot: Path, video: bool):
    """Run the real offline entry from a pristine copy, using no previous target."""
    package = package.resolve(strict=True)
    godot = godot.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="gw2-clean-") as directory:
        scratch = Path(directory)
        root = scratch / "source"
        print(f"Testing {export_player(root)} without re/ (video={video})", flush=True)
        inputs = {
            name: (root / name).read_bytes() for name in ("Cargo.toml", "Cargo.lock")
        }
        env = os.environ.copy()
        for key in (
            "PYTHONPATH",
            "PYTHONHOME",
            "GW2_REFERENCE",
            "CARGO_TARGET_DIR",
            "CARGO_BUILD_TARGET_DIR",
            "RUSTC_WRAPPER",
            "RUSTC_WORKSPACE_WRAPPER",
        ):
            env.pop(key, None)
        env.update(
            GW2_PYTHON=sys.executable, PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1"
        )
        for key in ("XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
            path = scratch / key.lower()
            path.mkdir()
            env[key] = str(path)
        windows = os.name == "nt"
        command = [str(root / "build.cmd")] if windows else ["bash", "build.sh"]
        command += [str(package), "--godot", str(godot), "--offline", "--build-only"]
        if video:
            command.append("--video-codecs")
        subprocess.run(command, cwd=root, env=env, check=True)
        for name, data in inputs.items():
            if (root / name).read_bytes() != data:
                raise ValueError(f"build modified {name}")
        verify_build(root, windows=windows, video=video)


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
    parser.add_argument("--godot", type=Path, help="local Godot executable for --check")
    parser.add_argument("--video-codecs", action="store_true")
    args = parser.parse_args()
    if args.export:
        if args.video_codecs or args.godot:
            parser.error("--godot and --video-codecs apply only to --check")
        print(f"Exported {export_player(args.export)} to {args.export}")
    else:
        if args.godot is None:
            parser.error("--check requires --godot")
        check_player(args.check, args.godot, args.video_codecs)


if __name__ == "__main__":
    main()
