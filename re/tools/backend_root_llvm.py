#!/usr/bin/env python3
"""Check the Linux root's two backend borrows in Rust 1.96 player builds.

Pass two pairs of Cargo target directories. In each pair the last rustc
invocation differs only in -Zmutable-noalias=yes versus no. The MIR and
LLVM dumps are diagnostic outputs, separate from the executable tests.
"""

import argparse
from pathlib import Path
import re

from level_key_sites import eq
from level_llvm_loads import BODY, IR, compare, part, rejected

ROOT = re.compile(r"^define void @[^\n(]+16GraphwarRootNode[^\n(]+5INode7process\(", re.M)
FIELD = re.compile(r"^  (%[\w.]+) = getelementptr inbounds nuw i8, ptr %self, i64 360$", re.M)
ARG = re.compile(r"dereferenceable\(608\) (%[\w.]+)\)$")
CALLS = ("15GraphwarBackend7process", "25GraphwarPlayScreenControl7process")


def mir(text):
    for name, callee in (
        ("pump_live_backend_frame", "GraphwarBackend"),
        ("process_frame_controls", "GraphwarPlayScreenControl"),
    ):
        pattern = re.compile(
            rf"^fn graphwar_root_node::<impl at src/graphwar_root_node.rs:[^\n]+>::{name}"
            r"\(_1: &mut GraphwarRootNode\) -> \(\) \{", re.M,
        )
        _, fn = part(text, pattern)
        eq(fn.count("copy (((*_1).11: std::rc::Rc<std::cell::RefCell<graphwar_backend::GraphwarBackend>>)"), 1)
        eq(fn.count(f"{callee}::process("), 1)


def trace(fn, noalias, reload):
    header = fn.splitlines()[0]
    eq("5INode7process(ptr noalias " in header, noalias)
    eq("dereferenceable(520) %self," in header, True)
    calls = []
    for method in CALLS:
        hits = list(re.finditer(r"^  invoke void @[^\n(]*" + method + r"\([^\n]+", fn, re.M))
        eq(len(hits), 1)
        arg = ARG.search(hits[0][0])
        if arg is None:
            raise AssertionError("missing backend argument")
        calls.append((hits[0].start(), arg[1]))
    (pump, first), (panel, second) = calls
    eq(pump < panel, True)
    fields = list(FIELD.finditer(fn, 0, panel))
    if not fields or fields[-1].start() >= pump:
        raise AssertionError("missing root field before backend poll")
    field = fields[-1]
    loads = list(re.compile(
        r"^  (%[\w.]+) = load ptr, ptr " + re.escape(field[1]) + r", align 8\b", re.M,
    ).finditer(fn, field.end(), panel))
    eq([op.start() < pump for op in loads], [True, False] if reload else [True])
    eq(first != second, reload)
    for arg, load, end in ((first, loads[0], pump), (second, loads[-1], panel)):
        gep = f"  {arg} = getelementptr inbounds nuw i8, ptr {load[1]}, i64 24"
        eq(fn[load.end():end].splitlines().count(gep), 1)
    return field[0], loads[-1][0], first, second


def inspect(path, noalias, reload, negative):
    text = (path / IR).read_text()
    eq('target triple = "x86_64-unknown-linux-gnu"' in text, True)
    eq('!"rustc version 1.96.0 (ac68faa20 ' in text, True)
    _, fn = part(text, ROOT)
    field, last, first, second = trace(fn, noalias, reload)
    if negative:
        rejected(trace, fn, not noalias, reload)
        rejected(trace, fn, noalias, not reload)
        rejected(trace, fn.replace(field, ""), noalias, reload)
        rejected(trace, fn.replace(last, ""), noalias, reload)
        arg = f"dereferenceable(608) {second})"
        pos = fn.index(arg, fn.index(CALLS[1] + "("))
        wrong = first if reload else "%other"
        rejected(trace, fn[:pos] + f"dereferenceable(608) {wrong})" + fn[pos + len(arg):], noalias, reload)
    print(f"noalias={noalias} loads={1 + reload} backend={first} panel={second}")


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", action="store_true", required=True)
    cli.add_argument("--negative", action="store_true")
    for role in ("before", "after"):
        cli.add_argument("--" + role, type=Path, nargs=2, metavar=("YES", "NO"), required=True)
    args = cli.parse_args()
    files = [(d / "release" / name).stat() for d in args.before + args.after for name in (IR, BODY)]
    eq(len({(f.st_dev, f.st_ino) for f in files}), 8)
    for after, pair in enumerate((args.before, args.after)):
        yes, no = [d / "release" for d in pair]
        compare([yes / BODY, no / BODY])
        mir((yes / BODY).read_text())
        print("after" if after else "before", "equal MIR, one backend field copy per helper")
        inspect(yes, True, bool(after), args.negative)
        inspect(no, False, True, args.negative)


if __name__ == "__main__":
    main()
