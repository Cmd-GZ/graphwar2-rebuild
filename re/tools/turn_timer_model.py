#!/usr/bin/env python3
"""Compare timer representations under one compiler and one target.

Count field layouts with normal Rust representation. Then inspect the emitted
reads, initialization, and two callers using valid Rust values only. These
are existence tests, not claims about the original field names or type.
"""

from argparse import ArgumentParser
from collections import Counter
from itertools import permutations
from math import factorial
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory
import re


BASE = """
#![crate_type="lib"]
#![allow(dead_code)]
use std::collections::HashMap;
struct Holder { order: Vec<u32>, current: usize }
enum Mode { Sequential, Simultaneous }
enum Deadline { Disabled, Active(u32) }
"""
TARGET = (96, 0, 24, 32, 40, 88)
FIELDS = {
    "nested": {"holder": "Holder"},
    "flat": {"order": "Vec<u32>", "current": "usize"},
}
TIMERS = {
    "option": {"deadline": "Option<u32>"},
    "custom": {"deadline": "Deadline"},
    "tuple": {"deadline": "(u32, u32)"},
    "scalars": {"deadline": "u32", "tick": "u32"},
}
OTHER = {"players": "HashMap<u32, Holder>", "mode": "Mode"}


def numbers(symbol):
    r = re.search(rb'c"([^"]+)"', symbol)
    assert r, symbol
    return tuple(re.sub(rb"\\([0-9A-Fa-f]{2})", lambda m: bytes([int(m[1], 16)]), r[1]))


def source():
    yield BASE
    for shape, first in FIELDS.items():
        owner = "holder." if shape == "nested" else ""
        for ty, timer in TIMERS.items():
            fields = first | timer | OTHER
            for i, perm in enumerate(permutations(fields)):
                name = f"Data_{shape}_{ty}_{i}"
                decl = ", ".join(f"{f}: {fields[f]}" for f in perm)
                offsets = [owner + "order", owner + "current", "deadline", "players", "mode"]
                if ty == "scalars":
                    offsets.append("tick")
                values = [f"std::mem::size_of::<{name}>() as u8"]
                values += [f"std::mem::offset_of!({name}, {f}) as u8" for f in offsets]
                yield f"struct {name} {{ {decl} }}"
                yield f"#[unsafe(no_mangle)] pub static {name}:[u8;{len(values)}]=[{', '.join(values)}];"


def go(cc, target):
    with TemporaryDirectory() as tmp:
        Path(tmp, "layouts.rs").write_text("\n".join(source()))
        run(
            [
                cc,
                "--target",
                target,
                "--edition=2024",
                "-Awarnings",
                "--emit=llvm-ir",
                "layouts.rs",
            ],
            cwd=tmp,
            check=True,
        )
        ir = Path(tmp, "layouts.ll").read_bytes()
    for shape in FIELDS:
        for ty in TIMERS:
            lines = [s for s in ir.splitlines() if s.startswith(f"@Data_{shape}_{ty}_".encode())]
            count = Counter(numbers(s) for s in lines)
            assert sum(count.values()) == factorial(len(FIELDS[shape] | TIMERS[ty] | OTHER))
            matched = count[TARGET + ((36,) if ty == "scalars" else ())]
            print(shape, ty, matched, "/", len(lines), count.most_common(1))
            assert (
                (matched == len(lines))
                if shape == "nested" and ty in ("option", "custom")
                else matched == 0
            )


def inspect(cc, target, cfg, root):
    args = [cc, "--target", target, "--edition=2024", "-O", "-Adead_code", "--emit=asm,llvm-ir"]
    for model in cfg:
        args.extend(("--cfg", model))
    run([*args, str(Path(__file__).resolve().with_suffix(".rs"))], check=True, cwd=root)
    ir = (root / "turn_timer_model.ll").read_bytes()
    asm = (root / "turn_timer_model.s").read_text()
    layout = numbers(next(row for row in ir.splitlines() if row.startswith(b"@LAYOUT =")))
    assert layout == (*TARGET, 8), layout
    pair = "pair" in cfg
    arm = target.startswith("aarch64")
    init = asm.split("\ninit:\n")[1].split("\tret")[0]
    assert (
        ("str\txzr" if pair else "str\twzr") in init
        if arm
        else ("movq\t$0," if pair else "movl\t$0,") in init
    )
    read = asm.split("\nread:\n")[1].split("\tret")[0]
    loads = re.findall(rb"load i32, [^\n]+", ir.split(b" @read(")[1].split(b"\n}")[0])
    assert (
        len(loads) == 2
        and (b"!range" not in loads[0]) == pair
        and (b"!noundef" in loads[1]) == pair
    ), loads
    for name in ("server", "panel"):
        block = asm.split(f"\n{name}:\n")[1]
        after = re.split(r"(?:callq\s+\*?|bl\s+)shared[^\n]*\n", block)[1].splitlines()[:6]
        bit = name == "panel" or "pattern" in cfg
        if arm:
            test = r"tb[n]?z\s+w0, #0," if bit else r"cmp\s+w0, #1$"
        else:
            test = r"testb\s+\$1, %al$" if bit else r"cmpl\s+\$1, %eax$"
        assert any(re.search(test, line) for line in after), (name, cfg, after)
    print(
        "+".join(cfg),
        "layout",
        *layout,
        "default bytes",
        8 if pair else 4,
        "server",
        "bit" if "pattern" in cfg else "word",
        "panel bit",
    )
    assert read.strip(), (target, cfg)
    return read


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--cc", default="rustc")
    p.add_argument(
        "--target",
        default="x86_64-unknown-linux-gnu",
        choices=("x86_64-unknown-linux-gnu", "x86_64-pc-windows-gnu", "aarch64-linux-android"),
    )
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    if "/" in args.cc:
        args.cc = str(Path(args.cc).resolve(strict=True))
    run([args.cc, "-V"], check=True)
    go(args.cc, args.target)
    with TemporaryDirectory() as tmp:
        variants = [("option",), ("custom",), ("option", "pattern"), ("pair", "control")]
        reads = [inspect(args.cc, args.target, cfg, Path(tmp)) for cfg in variants]
        assert len(set(reads)) == 1, reads
