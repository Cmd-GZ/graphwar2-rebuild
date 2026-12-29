#!/usr/bin/env python3
"""Export the committed desktop player or build it offline without the research tree."""

from __future__ import annotations

import argparse
from io import BytesIO
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

from check_player_export import check_export
from player_readmes import export_readmes
from player_workflow import standalone
from check_player_build_isolation import REPO_ROOT, audited_modules
from player_checks import INPUTS, check_tree, source_modules
import player_smoke
from player_smoke import (
    make_test_font as make_test_font,
    unlinked,
    verify_build as verify_build,
    verify_imported_audio as verify_imported_audio,
    verify_placeholders as verify_placeholders,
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
    # Older standalone exports predate the public CI script.
    workflow = ".github/workflows/native.yml"
    include_ci = git("ls-tree", commit, "--", "build_support/player_ci.py")
    paths = (*INPUTS, workflow) if include_ci else INPUTS
    archive = git(
        "-c", "core.autocrlf=false", "-c", "core.eol=lf", "-c", "tar.umask=0002",
        "archive", "--format=tar", commit, "--", *paths,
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
    if include_ci:
        path = unlinked(destination / workflow)
        path.write_bytes(standalone(path.read_bytes().decode("utf-8")).encode("utf-8"))
    check_tree(destination)
    if source_modules(destination) != audited_modules():
        raise ValueError("exported modules differ from the original module ledger")
    counts = check_export(REPO_ROOT, commit, destination)
    print(f"Checked {commit} against Git objects: {counts}", flush=True)
    return commit


def check_player(package: Path | None, godot: Path, video: bool):
    """Run the real offline entry from a pristine copy, using no previous target."""
    with tempfile.TemporaryDirectory(prefix="gw2-clean-") as directory:
        # On macOS /var can be an alias for /private/var. Use the same spelling
        # for the exported workspace and the paths in Cargo's dep-info.
        scratch = Path(directory).resolve(strict=True)
        root = scratch / "source"
        print(f"Testing {export_player(root)} without re/ (video={video})", flush=True)
        if not player_smoke.run_smoke(root, scratch, package, godot, video):
            raise ValueError("missing verified smoke outputs")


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
