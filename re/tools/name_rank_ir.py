#!/usr/bin/env python3
"""Classify Linux 1.96 v0 NameInfo copies in filtered LLVM IR dumps.

Use the paired flags in verification §588. Check SSA sources and destinations
rather than relying on pass ordinals or the numbering of local variables.
"""

import argparse
import gzip
from pathlib import Path
import re


def one(pattern, text):
    matches = re.findall(pattern, text, re.M)
    if len(matches) != 1:
        raise ValueError((pattern, matches[:3]))
    return matches[0]


def fields(ir):
    """Trace the String length into set_name across the borrow word store."""
    blocks = ir.split("\n\n")
    (head,) = [
        b for b in blocks if "13get_module_wk" in b and "19GraphwarNameManagerE" in b
    ]
    (setter,) = [b for b in blocks if "19GraphwarNameManager8set_name(" in b]
    _, tail = setter.split("store i64 -1,")
    destination = one(r"19GraphwarNameManager8set_name\(.* (%\d+)\)$", tail)

    def field(block, base, off):
        return one(rf"(%\d+) = getelementptr .*ptr {base}, i64 {off}$", block)

    def copy(block, size):
        return one(
            rf"@llvm\.memcpy\..*? (%\d+), ptr .*? (%\d+), i64 {size}, i1 false\)",
            block,
        )

    event = field(head, "%0", 8)
    if "@llvm.memcpy" in tail:
        dst, src = copy(tail, 24)
        if dst != destination:
            raise ValueError("copy bypasses setter")
        if src == event:
            return "event"
        tmp, origin = copy(head, 32)
        if tmp != src or origin != event:
            raise ValueError("not the same event copy")
        return "local"

    # Immediately after SROA the offset may be relative to the payload
    # instead of the enclosing event.
    if "ptr %0, i64 24\n" in head:
        length = field(head, "%0", 24)
    else:
        length = field(head, event, 16)
    value = one(rf"(%\d+) = load i64, ptr {length},", head)
    out = field(tail, destination, 16)
    if f"store i64 {value}, ptr {out}," not in tail:
        raise ValueError("length value does not reach setter")
    return "scalar"


def transition(text, phase, expected):
    snapshots = [
        (kind, ir)
        for kind, ir in re.findall(
            rf"; \*\*\* IR Dump (Before|After) {phase} on [^\n]*26handle_server_remote_event[^\n]*\n"
            rf"(?:; Function Attrs:[^\n]*\n)?(define [^\n]*26handle_server_remote_event\(.*?\n\}})",
            text,
            re.S,
        )
    ]
    if not snapshots or [k for k, _ in snapshots] != ["Before", "After"] * (
        len(snapshots) // 2
    ):
        raise ValueError(("missing pass pair", phase))
    count = 0
    for (_, before), (_, after) in zip(snapshots[::2], snapshots[1::2], strict=True):
        if fields(before) != "local":
            continue
        if fields(after) == expected:
            count += 1
    if count != 1:
        raise ValueError((phase, "local", expected, count))
    print(phase, "local ->", expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--early", type=Path, required=True)
    parser.add_argument("--deferred", type=Path, required=True)
    args = parser.parse_args()
    if args.early.samefile(args.deferred):
        parser.error("provide separate dumps")
    for path, phase, dst in (
        (args.early, "SROAPass", "scalar"),
        (args.deferred, "MemCpyOptPass", "event"),
    ):
        with gzip.open(path, "rt") as file:
            text = file.read()
        transition(text, phase, dst)
        end = text.rsplit("; *** IR Dump After InstCombinePass", 1)
        if (
            len(end) != 2
            or fields(end[1].split("# *** IR Dump After X86", 1)[0]) != dst
        ):
            raise ValueError("final instcombine differs")
        if args.negative:
            for changed in (
                text.replace(f"IR Dump Before {phase}", "removed"),
                text.replace("store i64 -1,", "store i64 0,"),
                text.replace("19GraphwarNameManager8set_name(", "other("),
            ):
                try:
                    transition(changed, phase, dst)
                except ValueError:
                    continue
                raise ValueError("accepted missing pass, borrow or setter")
            print("rejected 3 controls")


if __name__ == "__main__":
    main()
