#!/usr/bin/env python3
"""Reproduce the Linux x86-64 libm import experiment offline, or inspect saved libraries.

--build NEW_DIR requires a local Rust 1.96.0 bin directory (GW2_RUST_BIN),
Zig 0.13.0 executable (ZIG), cached Cargo sources and a modern GNU host.
--check DIR needs GNU readelf, the reference and the saved ELFs. No game is launched.
--matrix also builds/checks the plain and video variants targeting glibc
2.28, 2.29 and 2.31. The controls deliberately have different imports.
Only the dynamic imports are tested. A local fmodf body is outside this check.
"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
TARGET = "x86_64-unknown-linux-gnu"
ORIGINAL_SHA = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
PINNED_SHA = "f59fa28932c61bb6ec26f51cdf6858456cde20dab89d3b038b01820cc015dde4"
PLAIN_SHA = "f5aea6368a69f7fb147c5b7fe4e32c8798ecb9a6751abb4fe10de1e42c6183b9"
MATH = "cos exp expf log log10 pow sin sincos tan logf".split()
# Highest imported glibc version in this build, not the installed runtime.
CEILINGS = {"2.17": "2.17", "2.28": "2.28", "2.29": "2.29", "2.31": "2.30"}


def variants(matrix):
    yield "plain-native.so", None, False
    for target in CEILINGS if matrix else ("2.17",):
        for name in ("plain", "full"):
            yield f"{name}-glibc{target.replace('.', '')}.so", target, name == "full"


def sha(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def tool(path, *args, env=None):
    version = subprocess.check_output([path, *args], env=env, text=True).strip()
    print(f"{path} sha256={sha(path)}\n{version.splitlines()[0]}", flush=True)
    return version


def inspect(path):
    data = subprocess.check_output(
        ["readelf", "-W", "--dyn-syms", "-V", "-d", "-p", ".comment", path],
        text=True, env=dict(os.environ, LC_ALL="C"),
    )
    needed = re.findall(r"\(NEEDED\).*?\[([^]]+)\]", data)
    # Resolve version *indices* to providers. Several libraries offer GLIBC_2.2.5.
    providers = {}
    for block in data.split("File: ")[1:]:
        for index in re.findall(r"Flags:.*?Version:\s+(\d+)", block):
            providers[index] = block.split()[0]
    versions = re.findall(r"Name: GLIBC_([0-9.]+)\b", data)
    maximum = max(versions, key=lambda v: tuple(map(int, v.split("."))))
    imports = re.findall(r"\bUND[ \t]+(\S+)(?:[ \t]+\((\d+)\))?", data)
    maths = sorted(name for name, i in imports if providers.get(i) == "libm.so.6")
    watched = sorted(name for name, i in imports if name.partition("@")[0] in MATH)
    fmodf = [name for name, i in imports if name.partition("@")[0] == "fmodf"]
    comments = re.findall(r"^\s*\[\s*[0-9a-f]+\]\s+(.+)$", data, re.M)
    print(f"{path} sha256={sha(path)}\n  .comment={' | '.join(comments)}")
    print(f"  DT_NEEDED={needed} max=GLIBC_{maximum} fmodf_imports={fmodf}")
    print(f"  libm[{len(maths)}]={' '.join(maths)}")
    if maths != watched or fmodf or not needed or len(set(needed)) != len(needed):
        raise ValueError(f"{path}: unexpected imports or provider, watched={watched}")
    return maths, needed, maximum


def check(path, original, target, video):
    maths, needed, maximum = inspect(path)
    # The native negative control assumes post-2.29 libm defaults.
    versions = {}
    if target in (None, "2.29", "2.31"):
        versions.update(exp="2.29", log="2.29", pow="2.29")
    if target != "2.17":
        versions.update(expf="2.27", logf="2.27")
    expected = [name + "@GLIBC_" + versions.get(name, "2.2.5")
                for name in MATH if video or name != "logf"]
    print(f"  same_needed_set={set(needed) == set(original[1])} "
          f"same_needed_order={needed == original[1]} same_max={maximum == original[2]}")
    if maths != sorted(expected):
        raise ValueError(f"{path}: expected {sorted(expected)}")
    if target and (set(needed) != set(original[1]) or maximum != CEILINGS[target]):
        raise ValueError(f"{path}: glibc ceiling or DT_NEEDED set differs")


def prepare(player):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT / "re/tools"))
    from clean_player import export_player

    print(f"HEAD={export_player(player)} Cargo.lock={sha(player / 'Cargo.lock')}", flush=True)
    sys.path.insert(0, str(player))
    from build_support.client_toolchain import player_manifest

    manifest = player / "Cargo.toml"
    manifest.write_text(player_manifest(manifest.read_text(encoding="utf8")), encoding="utf8")
    # Preserve the exact plain control from the original import experiment.
    module = player / "compat/math/elf_math.rs"
    if sha(module) != PINNED_SHA:
        raise ValueError("elf_math.rs changed, review the experiment first")
    plain = b"""mod host {
    pub(crate) fn ln(x: f64) -> f64 {
        x.ln()
    }

    pub(crate) fn exp(x: f64) -> f64 {
        x.exp()
    }

    pub(crate) fn pow(x: f64, y: f64) -> f64 {
        x.powf(y)
    }
}

pub(crate) use host::{exp, ln, pow};
"""
    if hashlib.sha256(plain).hexdigest() != PLAIN_SHA:
        raise ValueError("unexpected plain Rust math fallback")
    module.write_bytes(plain)


def zig_env(work, zig, target):
    if target not in CEILINGS:
        raise ValueError(f"unexpected target {target}")
    env = dict(ZIG=str(zig), ZIG_GLOBAL_CACHE_DIR=str(work / "zig-cache"),
               ZIG_LOCAL_CACHE_DIR=str(work / "zig-local"))
    # cc-rs adds a Rust target spelling that Zig 0.13 cannot parse.
    for name, mode in (("CC", "cc"), ("CXX", "c++"), ("AR", "ar")):
        wrapper = work / name.lower()
        command = 'exec "$ZIG" ar "$@"' if mode == "ar" else f'''args=()
for arg in "$@"; do
    if [[ "$arg" != --target={TARGET} ]]; then args+=("$arg"); fi
done
exec "$ZIG" {mode} -target x86_64-linux-gnu.{target} "${{args[@]}}"'''
        wrapper.write_text("#!/usr/bin/env bash\n" + command + "\n", encoding="ascii")
        wrapper.chmod(0o700)
        env[name + "_x86_64_unknown_linux_gnu"] = str(wrapper)
    env["CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER"] = str(work / "cc")
    return env


def build(args, work, out):
    rust = args.rust_bin.resolve(strict=True)
    zig = args.zig.resolve(strict=True)
    home = work / "cargo-home"
    env = dict(HOME=str(work), TMPDIR=str(work), PATH=str(rust) + ":" + os.environ["PATH"],
               LC_ALL="C", CARGO_HOME=str(home), RUSTC=str(rust / "rustc"),
               CARGO_NET_OFFLINE="true", RUSTUP_AUTO_INSTALL="0", CARGO_BUILD_JOBS=str(args.jobs))
    for key in ("LIBCLANG_PATH", "LLVM_CONFIG_PATH"):
        if key in os.environ:
            env[key] = os.environ[key]
    rustc = tool(rust / "rustc", "-vV", env=env)
    cargo = tool(rust / "cargo", "--version", env=env)
    if (f"host: {TARGET}" not in rustc or not rustc.startswith("rustc 1.96.0 (ac68faa20 ")
            or "commit-hash: ac68faa20c58cbccd01ee7208bf3b6e93a7d7f96" not in rustc
            or not cargo.startswith("cargo 1.96.0 ") or tool(zig, "version", env=env) != "0.13.0"):
        raise ValueError("expected x86_64 GNU Rust 1.96.0 ac68faa20, Cargo 1.96.0, Zig 0.13.0")
    player = work / "player"
    prepare(player)
    # Keep Cargo's cache accounting and locks out of the supplied source cache.
    for name in ("registry", "git"):
        shutil.copytree(args.cargo_home / name, home / name, symlinks=True)
    for filename, version, video in variants(args.matrix):
        # Never reuse C objects between Zig targets. Cargo cannot see changes to
        # the target baked into our compiler and linker wrappers.
        dest = work / (version or "native")
        dest.mkdir(exist_ok=True)
        target = dest / "target"
        features = "player-build,video-codecs" if video else "player-build"
        command = [rust / "cargo", "build", "--lib", "--release", "--locked", "--offline",
                   "--target", TARGET, "--no-default-features", "--features", features]
        print(f"{filename}: {' '.join(map(str, command))}", flush=True)
        build_env = dict(env, CARGO_TARGET_DIR=str(target))
        if version:
            build_env.update(zig_env(dest, zig, version))
        subprocess.run(command, cwd=player, env=build_env, check=True)
        lib = target / TARGET / "release/libgw2_rebuild.so"
        if (player / "re").exists() or str(player / "re") + "/" in lib.with_suffix(".d").read_text():
            raise ValueError("unexpected research dependency")
        shutil.copy2(lib, out / filename)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--build", type=Path, metavar="NEW_DIR")
    action.add_argument("--check", type=Path, metavar="DIR", help="verify saved libraries from --build")
    parser.add_argument("--matrix", action="store_true", help="include glibc 2.28, 2.29 and 2.31 controls")
    parser.add_argument("--jobs", type=int, default=2, help="maximum local build jobs (default: 2)")
    parser.add_argument("--original", type=Path, default=ROOT / ".reference/game/libgraphwarrust.so")
    parser.add_argument("--rust-bin", type=Path, default=os.getenv("GW2_RUST_BIN"))
    parser.add_argument("--zig", type=Path, default=os.getenv("ZIG"))
    parser.add_argument("--cargo-home", type=Path, default=os.getenv("CARGO_HOME", ROOT / ".reference/cargo-home"))
    args = parser.parse_args()
    if args.build and not (args.rust_bin and args.zig):
        parser.error("--build requires --rust-bin and --zig or GW2_RUST_BIN and ZIG")
    if sha(args.original) != ORIGINAL_SHA:
        raise ValueError("expected the Linux 2.0.60 reference ELF")
    tool(Path(shutil.which("readelf") or "readelf").resolve(strict=True), "--version")
    original = inspect(args.original)
    if original[0] != sorted(x + "@GLIBC_2.2.5" for x in MATH) or original[2] != "2.17":
        raise ValueError("reference ABI self-check failed")
    out = (args.build or args.check).resolve()
    if args.build:
        if out.is_relative_to(ROOT) and not out.is_relative_to(ROOT / ".agent-work"):
            parser.error("use a new directory outside the source tree or under .agent-work")
        if args.jobs < 1:
            parser.error("job count must be positive")
        os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[:args.jobs])
        out.mkdir()
        with tempfile.TemporaryDirectory(prefix="scratch-", dir=out) as scratch:
            build(args, Path(scratch), out)
    for name, version, video in variants(args.matrix):
        check(out / name, original, version, video)
    print("PASS: host negative control, glibc import profiles", list(CEILINGS) if args.matrix else ["2.17"])


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"FAIL: {error}")
