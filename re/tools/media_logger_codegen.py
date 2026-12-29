#!/usr/bin/env python3
"""Isolate an Rc reload using one standalone source, not the game's LLVM IR.

Both routines clone the same Rc exactly once. lookup() first exposes a disjoint
shared slice to another callback. Compare Linux x86-64 assembly and the pass at
which LLVM first discards the second lookup load. No object is executed.
"""
import argparse
from pathlib import Path
import re
import subprocess
import tempfile


SOURCE = """
//! Isolate the Rc load before passing a temporary owner across a call boundary.
#![crate_type = "lib"]

use std::{cell::RefCell, rc::Rc};

type Logger = Rc<RefCell<Vec<String>>>;
type Path = fn(Logger) -> String;

#[repr(C)]
pub struct Root {
    state: [u8; 0x16b0],
    logger: Logger,
}

#[unsafe(no_mangle)]
pub fn direct(root: &mut Root, path: Path) -> String {
    path(Rc::clone(&root.logger))
}

#[unsafe(no_mangle)]
pub fn lookup(root: &mut Root, path: Path, read: fn(&[u8])) -> String {
    read(&root.state);
    path(Rc::clone(&root.logger))
}
"""


def phase(log):
    """Track loads in lookup only. Module dumps can include direct as well."""
    changes = []
    for block in re.split(r"(?m)(?=^\*\*\* IR Dump )", log):
        match = re.search(r"(?ms)^define void @lookup\(.*?^}", block)
        if match is None:
            continue
        header, body = match[0].split("\n", 1)
        root = header.split("%_0, ptr ", 1)[1].split("%root", 1)[0]
        n = body.count(" = load ptr, ptr ")
        assert n in (1, 2)
        item = (n, "readonly" in root)
        if not changes or changes[-1][0] != item:
            changes.append((item, block.splitlines()[0].split()[4]))
    return changes


def reads(assembly, name):
    body = assembly.split(f"\n{name}:\n", 1)[1].split(".Lfunc_end", 1)[0]
    loads = list(re.finditer(r"movq\s+5808\((%\w+)\), (%\w+)", body))
    assert len(loads) in (1, 2) and loads[-1][2] == "%rsi"
    assert loads[0][1] == loads[-1][1]
    [inc] = re.finditer(r"incq\s+\((%\w+)\)\s+je\s+", body)
    assert inc[1] == loads[0][2] and loads[0].end() <= inc.start()
    if len(loads) == 2:
        assert inc.end() < loads[1].start()
    assert body[:loads[0].start()].count("callq") == int(name == "lookup")
    assert body[loads[0].end():].count("callq") == 1
    return len(loads)


def check(compiler, version):
    compiler = compiler.absolute()
    info = subprocess.check_output([compiler, "-vV"], text=True)
    assert f"release: {version}\n" in info and "host: x86_64-unknown-linux-gnu\n" in info, info
    print(info.splitlines()[0], next(s for s in info.splitlines() if s.startswith("LLVM version")))
    with tempfile.TemporaryDirectory() as d:
        src, asm = Path(d) / "rc_field.rs", Path(d) / "rc_field.s"
        src.write_text(SOURCE)
        cmd = [compiler, "--edition=2024", "-O", f"--emit=asm={asm},llvm-ir={src.with_suffix('.ll')}", src]
        subprocess.run(cmd, check=True)
        output = asm.read_text()
        trace = subprocess.run(
            [*cmd, "-Cllvm-args=-print-changed", "-Cllvm-args=-filter-print-funcs=lookup"],
            stderr=subprocess.PIPE, text=True, check=True,
        )
        assert asm.read_text() == output, "instruction trace changed generated assembly"
    direct = reads(output, "direct")
    lookup = reads(output, "lookup")
    changes = phase(trace.stderr)
    print("direct", direct, "lookup", lookup, "lookup (loads, readonly)", changes)
    assert (direct, lookup) == (1, 2 if version == "1.96.0" else 1)
    expected = [((2, False), "Start")]
    if version != "1.96.0":
        expected += [((2, True), "PostOrderFunctionAttrsPass"), ((1, True), "EarlyCSEPass")]
    assert changes == expected


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--rustc96", type=Path, required=True)
    ap.add_argument("--rustc99", type=Path, required=True)
    ap.add_argument("--rustc101", type=Path)
    args = ap.parse_args()
    if not __debug__:
        ap.error("requires assertions")
    check(args.rustc96, "1.96.0")
    check(args.rustc99, "1.99.1")
    if args.rustc101:
        check(args.rustc101, "1.101.0")


if __name__ == "__main__":
    main()
