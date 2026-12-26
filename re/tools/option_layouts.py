#!/usr/bin/env python3
"""Compare Rust's writes for None without reading any uninitialized payload.

Only Linux x86-64 compilers matching the two observed layouts are expected in
--check mode. A type with an unrecognized store fails rather than falling back
to a size-based guess. The output is about code generation, not serialization.
"""

import argparse
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[2]
FIELDS = {"state": "GraphwarGameState", "instant": "std::time::Instant", "text": "String"}
OLD = {"state": (0, 8, 8), "instant": (8, 32, 10**9), "text": (0, 64, 1 << 63)}
NEW = {"state": (0, 8, 255), "instant": (8, 32, (1 << 32) - 1), "text": (0, 64, (1 << 64) - 1)}


def source():
    code = (ROOT / "src/graphwar_game_state_manager.rs").read_text()
    matches = re.findall(r"#\[repr\(u8\)\]\s+pub enum GraphwarGameState \{[^{}]*\}", code)
    if len(matches) != 1:
        raise ValueError("expected the project state enum with repr(u8)")
    code = "use std::mem::MaybeUninit;\n" + matches[0]
    for name, ty in FIELDS.items():
        code += f"""
#[no_mangle]
pub fn none_{name}(out: &mut MaybeUninit<Option<{ty}>>) {{
    out.write(None);
}}
"""
    return code


def field(ir, name):
    bodies = re.findall(rf"^define [^\n]*@none_{name}\([^\n]+\n(.*?)^\}}", ir, re.M | re.S)
    if len(bodies) != 1:
        raise ValueError(f"{name}: no unique definition")
    body = bodies[0]
    stores = re.findall(r"^ +store\b[^\n]+", body, re.M)
    if len(stores) != 1 or re.search(r"\b(call|invoke|atomicrmw)\b", body):
        raise ValueError(f"{name}: expected one simple store\n{body}")
    result = re.fullmatch(r" +store i(\d+) (-?\d+), ptr (%\S+?), align \d+.*", stores[0])
    if not result:
        raise ValueError(stores[0])
    width, constant, ptr = result.groups()
    offset = 0
    if ptr != "%out":
        (offset,) = re.findall(
            rf"^ +{re.escape(ptr)} = getelementptr [^,\n]*\bi8, ptr %out, i64 (\d+)$", body, re.M
        )
    return int(offset), int(width), int(constant) % (1 << int(width))


def observe(compiler):
    version = subprocess.check_output([compiler, "-vV"], text=True)
    if "host: x86_64-unknown-linux-gnu" not in version.splitlines():
        raise ValueError(version)
    ir = subprocess.run(
        [compiler, "--edition=2021", "-O", "--crate-type=lib", "--emit=llvm-ir", "-", "-o", "-"],
        input=source(),
        text=True,
        check=True,
        stdout=subprocess.PIPE,
    ).stdout
    return version.splitlines()[0], {k: field(ir, k) for k in FIELDS}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="require the two known layouts in order"
    )
    parser.add_argument(
        "--reference", type=Path, required=True, help="Linux release toolchain rustc"
    )
    parser.add_argument("--player", type=Path, required=True, help="local player toolchain rustc")
    args = parser.parse_args()
    for compiler, expected in [(args.reference, OLD), (args.player, NEW)]:
        version, rows = observe(compiler)
        print(version, *(f"{k} +{off}/i{width}={n:#x}" for k, (off, width, n) in rows.items()))
        if args.check and rows != expected:
            raise SystemExit(f"unexpected None encoding in {version}, expected {expected}")


if __name__ == "__main__":
    main()
