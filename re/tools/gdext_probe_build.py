#!/usr/bin/env python3
"""Build isolated Linux or Android players with pinned candidate bindings, entirely offline.

Run in the project root. The two Git object stores can be bare. Only tracked
files at the selected revision are extracted. No install, import or game launch.
"""

import argparse
import hashlib
import io
import re
import shutil
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path

import android_player
from check_player_build_isolation import (
    REPO_ROOT,
    cargo_env,
    check_binary,
    check_player_dep_info,
    parse_dep_info_files,
)
from clean_player import INPUTS, check_tree

sys.path.insert(0, str(REPO_ROOT))
from build_support.client_toolchain import player_manifest  # noqa: E402

GDEXT = (
    "477501f5318e9a46535dd5a187a9dd7eb1fc9d36",
    "068179cadefce44ff6dd1a6807de314cfa57362f",
)
API = (
    "3a0f8c3db2157974b18e14acb1d082ea4b6dcf5c",
    "433ed13215f0edbdea78b51bd2be242ff9a755b5",
)
UPSTREAM = REPO_ROOT / ".reference/upstream"
BINDINGS = {
    "godot",
    "godot-bindings",
    "godot-cell",
    "godot-codegen",
    "godot-core",
    "godot-ffi",
    "godot-macros",
    "gdextension-api",
}
VARIANTS = ("eager", "lazy", "old-eager", "old-lazy")
# Sorted paths within the two pinned checkouts, including the 4.6 API inputs.
# Only Linux uses godot-ffi/src/linux_reload_workaround.rs.
SOURCE_NAMES = {
    "x86_64": "62f859784b59d27ecabc124a0081d59be65a57db15fa1137881e1f99e753f6a7",
    "aarch64": "0d3f9e61f3d803b583ec19bfdb1d256fe236af16fd42e1a5f35bf1cc56f07561",
}
# Generated names and bytes. Strip only the variable Cargo build directory hash.
GENERATED = {
    "lazy": "ff8f10d7ba8f93403d27b6d2c7868282201eb9ebf83fe582dc435fdf71871565",
    "eager": "8a42518439dfdc711077a2b266f560f6dcf98cbb6cc3a4d89f4664b8fea5bb49",
}


def need(ok, detail):
    if not ok:
        raise ValueError(detail)


def git(repo, *args):
    return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=repo)


def extract(repo, commit, dest, paths=()):
    blob = git(repo, "archive", "--format=tar", commit, "--", *paths)
    dest.mkdir()
    with tarfile.open(fileobj=io.BytesIO(blob)) as archive:
        archive.extractall(dest, filter="data")


def checkout(repo, pin, dest):
    commit, tree = pin
    actual = git(repo, "rev-parse", "--verify", commit + "^{tree}").decode().strip()
    need(tree == actual, f"unexpected tree {actual} for {commit}")
    git(repo, "fsck", "--strict", "--no-dangling", commit)
    extract(repo, commit, dest)


def change(path, before, after, count=1):
    data = path.read_text()
    need(
        data.count(before) == count,
        f"{path.name}: expected {count} matches for {before}",
    )
    path.write_text(data.replace(before, after))


def prepare_old(root):
    change(
        root.parent / "gdext/Cargo.toml",
        'gdextension-api = { version = "0.5.0", git = "https://github.com/godot-rust/godot4-prebuilt", branch = "release-v0.5" }',
        'gdextension-api = { path = "../prebuilt", version = "=0.5.1" }',
    )
    change(
        root / "Cargo.toml",
        'godot = { version = "0.5", optional = true }',
        'godot = { path = "../gdext/godot", version = "=0.5.4", optional = true }',
    )
    change(
        root / "src/graphwar_game_recorder.rs",
        "godot::sys::is_godot_initialized()",
        "godot::sys::is_initialized()",
        2,
    )


def verify_lock(before, after, old):
    """Only the binding family may change. The research member may disappear."""
    orig, built = [tomllib.loads(data)["package"] for data in (before, after)]
    need(not any(p["name"] == "gw2-re" for p in built), "unexpected research member")
    keep = [p for p in orig if p["name"] not in BINDINGS and p["name"] != "gw2-re"]
    need(
        keep
        == [p for p in built if p["name"] not in BINDINGS and p["name"] != "gw2-re"],
        "unrelated Cargo resolution changed",
    )
    for name in sorted(BINDINGS):
        (base,) = [p for p in orig if p["name"] == name]
        (actual,) = [p for p in built if p["name"] == name]
        api = name == "gdextension-api"
        need(
            base["version"] == ("0.5.1" if api else "0.5.5")
            and base.get("source")
            == "registry+https://github.com/rust-lang/crates.io-index"
            and re.fullmatch("[0-9a-f]{64}", base.get("checksum", "")),
            f"unexpected baseline for {name}",
        )
        if old:
            projected = {
                k: v for k, v in base.items() if k not in ("source", "checksum")
            }
            projected["version"] = "0.5.1" if api else "0.5.4"
            need(actual == projected, f"unexpected path package {name}")
        else:
            need(actual == base, f"unexpected change for {name}")


def snapshot(root):
    """Remember exactly which files came from the two verified checkouts."""
    return {
        file: hashlib.sha256(file.read_bytes()).digest()
        for family in ("gdext", "prebuilt")
        for file in (root / family).rglob("*")
        if file.is_file() and file == file.resolve()
    }


def rustc_inputs(root, artifact):
    """Require the same crate-local paths for dep-info, cdylib and rlib."""
    deps = artifact.parent / "deps"
    info = deps / "gw2_rebuild.d"
    outputs = (info, deps / artifact.name, deps / artifact.with_suffix(".rlib").name)
    for out in outputs:
        need(out.is_file() and out.resolve() == out, f"missing or aliased output {out}")
    need(artifact.samefile(outputs[1]), "wrong rustc artifact")
    text = info.read_text()
    direct = parse_dep_info_files(text, root)
    sources = {
        "src/../" + path if path.startswith("compat/") else path for path in direct
    }
    need(
        len(sources) == len(direct) and all(p.startswith("src/") for p in sources),
        "expected crate-local rustc prerequisites",
    )
    lines = [line for line in text.splitlines() if line]
    for out, line in zip(outputs, lines[:3], strict=True):
        target, sep, inputs = line.partition(": ")
        need(sep and target.replace(r"\ ", " ") == str(out), "wrong rustc output")
        need(sorted(inputs.split()) == sorted(sources), "inconsistent rustc inputs")
    need(sorted(lines[3:]) == sorted(p + ":" for p in sources), "wrong rustc guards")
    return direct


def fingerprint(rows):
    return hashlib.sha256(
        "".join(row + "\n" for row in sorted(rows)).encode()
    ).hexdigest()


def generated_digest(release, generated):
    rows = []
    units = {}
    for file in generated:
        relative = file.relative_to(release)
        _, unit, out, *name = relative.parts
        family, _, _ = unit.rpartition("-")
        need(units.setdefault(family, unit) == unit, f"mixed outputs for {family}")
        canonical = "/".join(("build", family, out, *name))
        rows.append(canonical + "\t" + hashlib.sha256(file.read_bytes()).hexdigest())
    return fingerprint(rows)


def check_candidate(root, artifact, android, pinned, mode=None):
    """Cargo adds path dependencies to its .d rule. Check rustc and Cargo separately."""
    from gdext_layout import player_layout

    arch = "aarch64" if android else "x86_64"
    layout = player_layout(artifact, arch=arch, mode=mode)
    check_tree(root)
    if android:
        android_player.android(artifact)
    else:
        check_binary(artifact, "x86_64-unknown-linux-gnu")
    release = artifact.parent
    direct = rustc_inputs(root, artifact)
    errors = check_player_dep_info(direct, macos=android)
    need(not errors, errors)
    project = {root / name for name in direct}
    inputs = {root / item for item in android_player.cargo_inputs(root, artifact)}
    need(project <= inputs, "missing player inputs in Cargo rule")
    generated = set()
    sources = set()
    for file in inputs:
        need(file.is_file() and file.resolve() == file, f"invalid Cargo input {file}")
        if file in project:
            continue
        if file in pinned:
            need(
                hashlib.sha256(file.read_bytes()).digest() == pinned[file],
                f"changed binding input {file}",
            )
            sources.add(file)
            continue
        need(
            file.is_relative_to(release)
            and re.fullmatch(
                r"build/godot-(?:core|ffi)-[a-f0-9]{16}/out/(?:[a-zA-Z0-9_]+/)*[a-zA-Z0-9_]+\.rs",
                file.relative_to(release).as_posix(),
            ),
            f"foreign Cargo input {file}",
        )
        generated.add(file)
    need(
        len(sources) == (266 if android else 267) and len(generated) == 1038,
        f"unexpected binding inputs {len(sources)} + {len(generated)}",
    )
    names = fingerprint(p.relative_to(root.parent).as_posix() for p in sources)
    need(names == SOURCE_NAMES[arch], f"unexpected binding sources {names}")
    digest = generated_digest(release, generated)
    need(
        digest == GENERATED[layout.mode],
        f"unexpected {layout.mode} generated files {digest}",
    )
    print(
        "additional Cargo inputs",
        len(sources),
        "pinned and",
        len(generated),
        "generated",
        flush=True,
    )
    return len(project)


def assemble(args):
    args.out.mkdir()
    work = args.out.resolve(strict=True)
    variants = args.variant or VARIANTS
    if any(k.startswith("old-") for k in variants) or args.sources_only:
        checkout(args.gdext, GDEXT, work / "gdext")
        checkout(args.prebuilt, API, work / "prebuilt")
        print("Candidate binding and API", GDEXT[0], API[0], flush=True)
    if args.sources_only:
        return
    rev = (
        git(
            REPO_ROOT,
            "rev-parse",
            "--verify",
            "--end-of-options",
            args.revision + "^{commit}",
        )
        .decode()
        .strip()
    )
    print("Project", rev, flush=True)
    for old in (False, True):
        group = [k for k in variants if k.startswith("old-") == old]
        if not group:
            continue
        root = work / ("old" if old else "current")
        extract(REPO_ROOT, rev, root, INPUTS)
        manifest = root / "Cargo.toml"
        manifest.write_text(player_manifest(manifest.read_text()))
        if old:
            prepare_old(root)
            pinned = snapshot(work)
        check_tree(root)
        target = work / (root.name + "-target")
        env = (
            android_player.android_env(target, args.android_ndk)
            if args.android_ndk
            else cargo_env(target)
        )
        env.pop("CARGO_BUILD_TARGET", None)
        env["CARGO_NET_OFFLINE"] = "true"
        version = subprocess.check_output(
            [env.get("RUSTC") or "rustc", "-vV"], text=True, cwd=root, env=env
        )
        need(
            "host: x86_64-unknown-linux-gnu" in version.splitlines(),
            "expected Linux x86-64 rustc",
        )
        print(version, flush=True)
        lock = root / "Cargo.lock"
        baseline = lock.read_text()
        cmd = [
            "cargo",
            "metadata",
            "--offline",
            "--format-version",
            "1",
            "--filter-platform",
            android_player.ANDROID if args.android_ndk else "x86_64-unknown-linux-gnu",
            "--no-default-features",
            "--features",
            "player-build",
        ]
        subprocess.run(cmd, env=env, cwd=root, check=True, stdout=subprocess.DEVNULL)
        verify_lock(baseline, lock.read_text(), old)
        for mode in group:
            features = "player-build" + (
                ",godot/lazy-function-tables" if mode.endswith("lazy") else ""
            )
            build = [
                "cargo",
                "build",
                "--locked",
                "--offline",
                "--release",
                "--lib",
                "--no-default-features",
                "--features",
                features,
            ]
            if args.android_ndk:
                build.extend(["--target", android_player.ANDROID])
            print(mode, *build, flush=True)
            subprocess.run(build, cwd=root, env=env, check=True)
            check_tree(root)
            artifact = (
                target / android_player.ANDROID if args.android_ndk else target
            ) / "release/libgw2_rebuild.so"
            if old:
                inputs = check_candidate(
                    root,
                    artifact,
                    bool(args.android_ndk),
                    pinned,
                    mode.removeprefix("old-"),
                )
            elif args.android_ndk:
                inputs = android_player.verify(root, target)
            else:
                check_binary(artifact, "x86_64-unknown-linux-gnu")
                inputs = android_player.verify_inputs(root, artifact, is_android=False)
            if not old:
                from gdext_layout import player_layout

                player_layout(
                    artifact,
                    arch="aarch64" if args.android_ndk else "x86_64",
                    mode=mode,
                )
            print(inputs, "player inputs, no re/", flush=True)
            dest = work / mode
            dest.mkdir()
            so = dest / artifact.name
            shutil.copy2(artifact, so)
            print(mode, hashlib.sha256(so.read_bytes()).hexdigest(), so, flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument(
        "--out", required=True, type=Path, help="new directory with an existing parent"
    )
    p.add_argument("--revision", default="HEAD", help="project Git revision")
    p.add_argument(
        "--sources-only",
        action="store_true",
        help="extract only the two pinned dependencies",
    )
    p.add_argument(
        "--variant",
        action="append",
        choices=VARIANTS,
        help="repeatable, default all four",
    )
    p.add_argument("--gdext", type=Path, default=UPSTREAM / "gdext-477501f.git")
    p.add_argument(
        "--prebuilt", type=Path, default=UPSTREAM / "godot4-prebuilt-3a0f8c3.git"
    )
    p.add_argument(
        "--android-ndk",
        type=Path,
        help="build Android ARM64 instead, from a Linux host",
    )
    args = p.parse_args()
    if args.variant and len(args.variant) != len(set(args.variant)):
        p.error("duplicate build")
    if args.sources_only and args.android_ndk:
        p.error("sources-only does not use an NDK")
    if args.sources_only:
        need(not args.variant, "cannot select a build in sources-only mode")
    assemble(args)


if __name__ == "__main__":
    main()
