#!/usr/bin/env python3
"""Prepare clean Windows math controls, or verify the files built on the guest.

Use 'prepare' in the full checkout. On Windows keep this script next to a
trusted copy of build_support/player_checks.py, outside either source tree.
Pass a distinct, new stamp path to 'before' and reuse it for the same tree
after the portable build. 'cargo' is a partial diagnostic if 'both' fails.
"""

import argparse
import hashlib
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
SUPPORT = (
    HERE if (HERE / "player_checks.py").is_file() else HERE.parents[1] / "build_support"
)
sys.path.insert(0, str(SUPPORT))
import player_checks as pc  # noqa: E402

EDITS = {
    "src/lib.rs": (
        b'#[path = "../compat/math/mod.rs"]\nmod function_math;\n',
        b"use std::primitive::f64 as function_math;\n",
    ),
    "src/math_function.rs": (b"function_math::pow(a, b)", b"function_math::powf(a, b)"),
}


def variant(name, data):
    if name not in EDITS:
        return data
    old, new = EDITS[name]
    pc.require(
        data.count(old) == 1 and new not in data, f"unexpected math binding in {name}"
    )
    return data.replace(old, new)


def prepare(destination, commit):
    from clean_player import export_player

    destination = destination.absolute()
    destination.mkdir()
    with TemporaryDirectory(dir=destination) as tmp:
        base = Path(tmp) / "reference"
        pc.require(
            export_player(base, commit=commit) == commit, "wrong source revision"
        )
        sources = {}
        for path in sorted(base.rglob("*")):
            if path.is_symlink():
                pc.require(
                    path.resolve(strict=True).is_relative_to(base),
                    "external source link",
                )
                # Model a Windows checkout without developer-mode symlinks.
                data = os.readlink(path).encode("utf-8")
            elif path.is_file():
                data = path.read_bytes()
            else:
                continue
            sources[path.relative_to(base).as_posix()] = data
        pc.require(EDITS.keys() <= sources.keys(), "missing math input")
        for mode in ("adapter", "f64"):
            filename = destination / (mode + ".zip")
            with ZipFile(filename, "x") as archive:
                for name, data in sources.items():
                    if mode == "f64":
                        data = variant(name, data)
                    archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
            print(mode, commit, len(sources), digest(filename))


GNU = "x86_64-pc-windows-gnu"
DLL = "gw2_rebuild.dll"
# git ls-tree -r --name-only d877e89e src | sha256sum
NAMES = "4e627077741b72e169f19b6ed5b5ad649181783533ff9836cab7ad67a80f3636"


def digest(path):
    pc.require(path.is_file() and path.resolve() == path, f"missing or linked {path}")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check(root, mode, stamp, phase):
    pc.require(
        mode in ("adapter", "f64") and phase in ("before", "cargo", "both"),
        "bad arguments",
    )
    pc.require(
        root.resolve(strict=True) == root
        and stamp.resolve() == stamp
        and not stamp.is_relative_to(root),
        "use an absolute export and an external stamp",
    )
    work = root / ".gw2-build"
    pc.require(
        not os.path.lexists(root / "re") and not list(work.glob("player-*")),
        "not clean",
    )
    for name, (adapter, standard) in EDITS.items():
        have, absent = (adapter, standard) if mode == "adapter" else (standard, adapter)
        data = (root / name).read_bytes()
        pc.require(
            data.count(have) == 1 and absent not in data,
            f"unexpected {mode} source in {name}",
        )
    modules = pc.source_modules(root)
    names = {"src/lib.rs"} | modules
    pc.require(
        hashlib.sha256("".join(n + "\n" for n in sorted(names)).encode()).hexdigest()
        == NAMES,
        "wrong exported module list",
    )
    names |= {"Cargo.toml", "Cargo.lock"} | pc.REQUIRED_COMPAT_WINDOWS
    snapshot = [str(root), mode, *(digest(root / n) for n in sorted(names))]
    seal = hashlib.sha256("\n".join(snapshot).encode()).hexdigest()
    if phase == "before":
        for name in ("target", "client", "smoke.log"):
            pc.require(not os.path.lexists(work / name), f"prior {name} in test tree")
        with stamp.open("x", encoding="ascii") as f:
            f.write(seal)
        print("FRESH", mode, seal)
        return

    pc.require(stamp.read_text("ascii") == seal, "source, directory or profile changed")
    lib = work / "target" / GNU / "release" / DLL
    dep = lib.with_suffix(".d")
    installed = work / "client" / DLL
    pc.require(
        list((work / "target").glob("*/release/" + DLL)) == [lib], "ambiguous target"
    )
    sha = digest(lib)
    pc.require(lib.stat().st_size and sha == digest(installed), "deployment mismatch")
    files = set(pc.direct_player_inputs(root, lib))
    pc.require(output(dep.read_text("utf-8")) == lib, "expected a DLL rule")
    if mode == "adapter":
        errors = pc.player_input_errors(files, modules, windows=True)
        pc.require(not errors, repr(errors))
    else:
        expected = (modules - {pc.VIDEO_WRITER}) | {
            "src/lib.rs",
            "compat/runtime/bot_workers.rs",
        }
        pc.require(
            files == expected, f"unexpected f64 inputs {sorted(expected ^ files)}"
        )

    artifacts = [lib, dep, installed]
    if phase == "both":
        raw = lib.parent / "deps" / DLL
        rust = raw.with_suffix(".d")
        pc.require(digest(raw) == sha, "rustc DLL mismatch")
        raw_hash = digest(rust)
        lines = re.sub(r"\\\r?\n", " ", rust.read_text("utf-8")).splitlines()
        rules = [r for r in lines if ": " in r and output(r) == raw]
        pc.require(len(rules) == 1, "expected one rustc DLL rule")
        # rustc may spell inputs relative to the crate; keep .. until live checks.
        inputs = [
            root / unescape(token)
            for token in re.findall(r"(?:\\[ \t]|[^\s])+", rules[0].partition(": ")[2])
        ]
        full = "dll: " + " ".join(str(p).replace(" ", r"\ ") for p in inputs)
        got = pc.parse_dep_info_files(full, root, require_direct=True, live_inputs=True)
        pc.require(
            set(got) == files, f"rustc/Cargo input mismatch {sorted(set(got) ^ files)}"
        )
        artifacts += [raw, rust]
    for p in artifacts:
        pc.require(p.stat().st_mtime_ns >= stamp.stat().st_mtime_ns, f"stale {p}")
    counts = tuple(
        sum(n.startswith(d + "/") for n in files) for d in ("src", "compat", "re")
    )
    print(
        "DEPS",
        phase,
        mode,
        counts,
        "dll",
        sha,
        "cargo",
        digest(dep),
        "rustc",
        raw_hash if phase == "both" else "not-checked",
    )


def unescape(token):
    return re.sub(r"\\([ \t:])", r"\1", token)


def output(rule):
    return Path(unescape(rule.partition(": ")[0]))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    actions = p.add_subparsers(dest="phase", required=True)
    export = actions.add_parser("prepare")
    export.add_argument("commit")
    export.add_argument("destination", type=Path)
    for name in ("before", "cargo", "both"):
        verify = actions.add_parser(name)
        verify.add_argument("mode", choices=("adapter", "f64"))
        verify.add_argument("root", type=Path)
        verify.add_argument("stamp", type=Path)
    a = p.parse_args()
    if a.phase == "prepare":
        prepare(a.destination, a.commit)
    else:
        check(a.root, a.mode, a.stamp, a.phase)


if __name__ == "__main__":
    main()
