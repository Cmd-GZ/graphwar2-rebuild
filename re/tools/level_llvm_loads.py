#!/usr/bin/env python3
"""C-33. Recheck Linux player codegen before inlining the two button arms.

Input is a controlled build triplet of the old source, not a trace of the
original compiler. Use --symbol with the normal build to filter LLVM dumps.
All directory arguments point at separate Cargo target directories.
"""

import argparse
import hashlib
from pathlib import Path
import re

from level_key_sites import ACTIONS, LinuxProbe, eq, linux_machine

NAME = re.compile(r'^define [^\n@]*@"?([^"(\n]*14on_start_level(?:17h\w+E)?)"?\(', re.M)
MIR = re.compile(
    r"^fn graphwar_root_node::<impl [^\n]+>::on_start_level\(_1: &mut GraphwarRootNode\) -> \(\) \{",
    re.M,
)
PASS = re.compile(r"^; \*\*\* IR Dump After (.*?) on .*? \*\*\*$", re.M)
LIB = "libgw2_rebuild.so"
IR = "deps/gw2_rebuild.ll"
BODY = "deps/gw2_rebuild.mir"


def part(text, pattern):
    matches = list(pattern.finditer(text))
    eq(len(matches), 1)
    match = matches[0]
    end = text.find("\n}", match.end())
    if end < 0:
        raise AssertionError("missing function end")
    return match, text[match.start() : end]


def symbol(path):
    return part((path / IR).read_text(), NAME)[0][1]


def check_mir(text):
    _, fn = part(text, MIR)
    blocks = {
        int(k): v
        for k, v in re.findall(r"^    bb(\d+): \{(.*?)^    \}", fn, re.M | re.S)
    }
    copies = "copy (((*_1).11: std::rc::Rc<std::cell::RefCell<graphwar_backend::GraphwarBackend>>)"
    eq(fn.count(copies), 3)
    eq("1: bb1," in blocks[0], True)
    for i, name in enumerate(ACTIONS):
        begin, call = 1 + i * 2, 14 + i * 2
        eq(copies in blocks[begin], True)
        eq(f"0: bb{call}," in blocks[begin], True)
        eq(f"GraphwarBackend::{name}(" in blocks[call], True)
        eq(f"return: bb{begin + 1}," in blocks[call], True)
        drop = blocks[begin + 1]
        eq("drop(" in drop and f"return: bb{begin + 2}," in drop, True)


def shape(text, target):
    match, fn = part(text, NAME)
    eq(match[1], target)
    fields = set(
        re.findall(r"^  (%[\w.]+) = getelementptr .*?ptr %self, i64 360\b", fn, re.M)
    )
    loads = re.findall(r"^  %[\w.]+ = load ptr, ptr (%[\w.]+),", fn, re.M)
    return len(fields), sum(p in fields for p in loads)


def transitions(text, target, old):
    # Stop before the legacy codegen dumps, which may repeat the same function.
    text, sep, _ = text.partition("\n*** IR Dump After ")
    eq(bool(sep), True)
    headers = list(PASS.finditer(text))
    eq(len(headers), 114 if old else 115)
    eq(headers[-1][1], "NameAnonGlobalPass" if old else "AssignGUIDPass")
    last, changes = None, []
    for i, header in enumerate(headers):
        end = headers[i + 1].start() if i + 1 < len(headers) else len(text)
        now = shape(text[header.end() : end], target)
        if now != last:
            changes.append((i + 1, header[1], now))
            last = now
    eq(
        changes,
        [
            (1, "MemProfRemoveInfo", (3, 3)),
            (10, "EarlyCSEPass", (1, 3)),
            (28 if old else 25, "EarlyCSEPass", (1, 1)),
        ],
    )
    return changes


def compare(files):
    digests = set()
    for path in files:
        with path.open("rb") as stream:
            digests.add(hashlib.file_digest(stream, "sha256").digest())
    eq(len(digests), 1)


def rejected(fn, *args):
    try:
        fn(*args)
    except AssertionError:
        return
    raise AssertionError("accepted damaged compiler evidence")


def check(opt):
    pre, post, logged = (d / "release" for d in (opt.pre, opt.post, opt.logged))
    paths = [p.resolve() for p in (pre, post, logged)]
    eq(len(set(paths)), 3)
    compare([d / BODY for d in paths])
    for name in (IR, LIB):
        compare([post / name, logged / name])
    mir = (post / BODY).read_text()
    check_mir(mir)
    target = symbol(post)
    eq(shape((pre / IR).read_text(), target), (3, 3))
    eq(shape((post / IR).read_text(), target), (1, 1))
    trace = opt.trace.read_text()
    old = target.startswith("_ZN")
    print("LLVM address/load transitions", transitions(trace, target, old))
    if opt.negative:
        rejected(check_mir, mir.replace("GraphwarBackend::setup_level(", "different("))
        rejected(transitions, trace.replace("EarlyCSEPass", "other", 1), target, old)
        rejected(
            transitions, trace[: trace.rindex("; *** IR Dump After ")], target, old
        )
        rejected(
            transitions,
            trace.replace("ptr %self, i64 360", "ptr %self, i64 368", 1),
            target,
            old,
        )
        print("rejected four MIR/IR controls")
    for d, inline, owners in [(pre, False, (0, 1, 2)), (post, True, (0, 0, 0))]:
        machine = linux_machine(d / LIB, False)
        probe = LinuxProbe("inline/player" if inline else "player", machine)
        eq(probe.old_abi, old)
        probe.owners = owners
        probe.run(opt.negative)


class ReadyReplacement(LinuxProbe):
    def capture(self, i, a, b):
        super().capture(i, a, b)
        if self.rotate and i == 1:
            # Backend C did not run the previous call. Supply a ready client
            # so the inlined setup guard reaches the stub on both builds.
            self.m.wq(self.backends[2] + 0x1F8, 1)


def check_alias(pair, negative):
    yes, no = (d / "release" for d in pair)
    compare([yes / BODY, no / BODY])
    check_mir((yes / BODY).read_text())
    for d, enabled in [(yes, True), (no, False)]:
        target = symbol(d)
        ir = (d / IR).read_text()
        [header] = [
            line
            for line in ir.splitlines()
            if line.startswith("define ") and target in line
        ]
        eq("ptr noalias " in header.partition(target)[2], enabled)
        eq(shape(ir, target), (1, 1 if enabled else 3))
        probe = ReadyReplacement("inline/player", linux_machine(d / LIB, False))
        eq((probe.old_abi, probe.client_inlined), (True, False))
        probe.owners = (0, 0, 0) if enabled else (0, 1, 2)
        probe.run(negative)
        print("mutable-noalias", enabled, "synthetic ready C", probe.owners)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--check", action="store_true")
    choice.add_argument("--symbol", type=Path)
    choice.add_argument(
        "--alias-pair",
        nargs=2,
        type=Path,
        metavar=("ENABLED", "DISABLED"),
        help="compare two rustc 1.96.0 mutable-noalias controls",
    )
    for field in ("pre", "post", "logged", "trace"):
        parser.add_argument("--" + field, type=Path)
    parser.add_argument("--negative", action="store_true")
    opt = parser.parse_args()
    if not __debug__:
        parser.error("do not use -O")
    paths = (opt.pre, opt.post, opt.logged, opt.trace)
    if opt.alias_pair:
        if any(paths):
            parser.error("--alias-pair is a separate experiment")
        check_alias(opt.alias_pair, opt.negative)
    elif opt.symbol:
        if any(paths) or opt.negative:
            parser.error("--symbol takes only the normal build directory")
        print(symbol(opt.symbol / "release"))
    else:
        if not all(paths):
            parser.error("--check needs --pre, --post, --logged and --trace")
        check(opt)


if __name__ == "__main__":
    main()
