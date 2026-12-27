#!/usr/bin/env python3
"""Build isolated Linux or Android players with pinned candidate bindings, entirely offline.

Run in the project root. The two Git object stores can be bare. Only tracked
files at the selected revision are extracted. Either locked dependency family
can be the starting point. No install, import or game launch.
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

HISTORICAL = "7d5eee141cd7143dbabb5b518b5e868153677426"
GDEXT = (
    "477501f5318e9a46535dd5a187a9dd7eb1fc9d36",
    "068179cadefce44ff6dd1a6807de314cfa57362f",
)
API = (
    "3a0f8c3db2157974b18e14acb1d082ea4b6dcf5c",
    "433ed13215f0edbdea78b51bd2be242ff9a755b5",
)
UPSTREAM = REPO_ROOT / ".reference/upstream"
REGISTRY = "registry+https://github.com/rust-lang/crates.io-index"
REGISTRY_GODOT = 'godot = { version = "0.5", optional = true }'
PINNED_GODOT = f'godot = {{ git = "https://github.com/godot-rust/gdext", rev = "{GDEXT[0]}", version = "=0.5.4", features = ["lazy-function-tables"], optional = true }}'
REGISTRY_INIT = "godot::sys::is_godot_initialized()"
PINNED_INIT = "godot::sys::is_initialized()"
# Exact checksums for the 0.5.5 comparison, even on a shallow Git-only checkout.
BINDINGS = {
    "gdextension-api": "3489a9e7463353467db3cfe3eb12de31c9b6200e4f928bde4959bf5db5b31d2f",
    "godot": "e21dfe3a0c8c253cb293a4f915f2359fdb4cf45a4d0557cb1841ea99aae4edfb",
    "godot-bindings": "7ce6fed360f27cc44ee188246880bb842cdb96bf13aec1d0ec31cccfa50b1cf6",
    "godot-cell": "edc4695597110f27de8f0adbdf3afd01692e3596cc89de2aaa2a42d31b93bfc4",
    "godot-codegen": "08409103fba47d9cb5b64dcb0b679b06ba3153d9c96d5e918bb97f065d553c60",
    "godot-core": "40ab630dbc7ce797f09eda29025ebadab1b700778c988ad19c47bddc51874a90",
    "godot-ffi": "18c296047c042d74828b2cb2e71bbadd22dd4ff98346c696b6c0a4a5decbf57f",
    "godot-macros": "c9ffca7ec0dfad5885a96b3819b3dafc1014c36d2931464f96d9ab0bee87b52e",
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


def prepare_recorder(root, before, after):
    """Only the historical GameFiles adapter needs a binding-specific rename."""
    path = root / "src/graphwar_game_recorder.rs"
    data = path.read_text()
    signatures = re.findall(r"(?m)^[ \t]*(pub fn save_game\b.*)$", data)
    direct = "pub fn save_game(&mut self) {"
    binding = r"\b(?:sys|is_(?:godot_)?initialized)\b"
    if direct in signatures:
        need(
            signatures == [direct]
            and not re.search(r"\b(?:GameFiles|ReplayStorage)\b", data)
            and not re.search(binding, data),
            "unexpected direct recorder",
        )
        return
    remaining, count = re.subn(r"\b" + re.escape(before), "", data)
    need(
        count == 2 and not re.search(binding, remaining),
        f"recorder: expected 2 calls to {before} and no other sys references",
    )
    if before != after:
        path.write_text(data.replace(before, after))


def prepare_old(root):
    prepare_recorder(root, REGISTRY_INIT, PINNED_INIT)
    change(
        root.parent / "gdext/Cargo.toml",
        'gdextension-api = { version = "0.5.0", git = "https://github.com/godot-rust/godot4-prebuilt", branch = "release-v0.5" }',
        'gdextension-api = { path = "../prebuilt", version = "=0.5.1" }',
    )
    change(
        root / "Cargo.toml",
        REGISTRY_GODOT,
        'godot = { path = "../gdext/godot", version = "=0.5.4", optional = true }',
    )


def verify_lock(before, after, old):
    """Only the binding family may change. The research member may disappear."""
    first, last = map(tomllib.loads, (before, after))
    orig, built = first.pop("package"), last.pop("package")
    need(first == last, "unexpected lockfile metadata")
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
            and base.get("source") == REGISTRY
            and base.get("checksum") == BINDINGS[name],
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


def registry_lock(manifest, lock):
    """Normalize the eight pinned sources without letting Cargo select versions."""
    dep = tomllib.loads(manifest)["dependencies"]["godot"]
    pinned = dep == tomllib.loads(PINNED_GODOT)["godot"]
    need(
        pinned or dep == tomllib.loads(REGISTRY_GODOT)["godot"],
        "unexpected godot dependency",
    )
    packages = tomllib.loads(lock)["package"]
    for name, checksum in BINDINGS.items():
        (pkg,) = [p for p in packages if p["name"] == name]
        api = name == "gdextension-api"
        version = "0.5.1" if api else "0.5.5"
        if pinned:
            source = (
                f"git+https://github.com/godot-rust/godot4-prebuilt?branch=release-v0.5#{API[0]}"
                if api
                else f"git+https://github.com/godot-rust/gdext?rev={GDEXT[0]}#{GDEXT[0]}"
            )
            pinned_version = "0.5.1" if api else "0.5.4"
            before = (
                f'name = "{name}"\nversion = "{pinned_version}"\nsource = "{source}"'
            )
            after = f'name = "{name}"\nversion = "{version}"\nsource = "{REGISTRY}"\nchecksum = "{checksum}"'
            need(
                pkg["version"] == pinned_version
                and pkg.get("source") == source
                and "checksum" not in pkg
                and lock.count(before) == 1,
                f"unexpected Git package {name}",
            )
            lock = lock.replace(before, after)
        else:
            need(
                pkg["version"] == version
                and pkg.get("source") == REGISTRY
                and pkg.get("checksum") == checksum,
                f"unexpected registry package {name}",
            )
    return lock


def prepare_registry(root):
    """Restore the neutral baseline only inside the extracted player tree."""
    manifest = root / "Cargo.toml"
    lock = root / "Cargo.lock"
    before = lock.read_text()
    baseline = registry_lock(manifest.read_text(), before)
    prepare_recorder(
        root, PINNED_INIT if baseline != before else REGISTRY_INIT, REGISTRY_INIT
    )
    if baseline != before:
        change(manifest, PINNED_GODOT, REGISTRY_GODOT)
        lock.write_text(baseline)


def baseline_revision(name):
    rev = (
        git(REPO_ROOT, "rev-parse", "--verify", "--end-of-options", name + "^{commit}")
        .decode()
        .strip()
    )
    registry_lock(
        git(REPO_ROOT, "show", rev + ":Cargo.toml").decode(),
        git(REPO_ROOT, "show", rev + ":Cargo.lock").decode(),
    )
    return rev


def assemble(args):
    if not args.sources_only:
        rev = baseline_revision(args.revision)
    args.out.mkdir()
    work = args.out.resolve(strict=True)
    variants = args.variant or VARIANTS
    if any(k.startswith("old-") for k in variants) or args.sources_only:
        checkout(args.gdext, GDEXT, work / "gdext")
        checkout(args.prebuilt, API, work / "prebuilt")
        print("Candidate binding and API", GDEXT[0], API[0], flush=True)
    if args.sources_only:
        return
    print("Project", rev, flush=True)
    for old in (False, True):
        group = [k for k in variants if k.startswith("old-") == old]
        if not group:
            continue
        root = work / ("old" if old else "current")
        extract(REPO_ROOT, rev, root, INPUTS)
        manifest = root / "Cargo.toml"
        manifest.write_text(player_manifest(manifest.read_text()))
        prepare_registry(root)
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
    p.add_argument(
        "--revision",
        default=HISTORICAL,
        help="project revision locked to 0.5.5 or 477501f (default %(default)s)",
    )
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
