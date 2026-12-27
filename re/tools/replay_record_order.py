#!/usr/bin/env python3
"""Check which event the Linux recorder reads after pushing the cloned event.

The reference and current player read the source again. The older separate
record method consumed the clone by value. Clone internals vary by compiler,
so require source access but do not pin its count before the Vec length store.
"""

import argparse
from pathlib import Path

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

from replay_storage_pair import IP, Recorder, check

# A state, an owned string, the first and repeated endings, and a return to setup.
CASES = (
    (2, 1, ("state=2",)),
    ("alpha", 2, ()),
    (6, 3, ("state=6", "len=0")),
    (6, 1, ("state=6",)),
    (1, 2, ("len=0", "state=1")),
)


def sequence(path=None, previous=False):
    vm = Recorder(path)
    if path:
        check(
            (vm.s.record is not None) == previous,
            "expected a different record boundary",
        )
    rows = []
    reads = {vm.tick + 88: "tick", vm.event: "tag", vm.event + 8: "value"}
    writes = {vm.body + 16: "len", vm.body + 48: "state"}

    def read(u, _, addr, size, value, data):
        if addr in reads:
            rows.append((reads[addr], u.reg_read(IP)))

    def write(u, _, addr, size, value, data):
        rows.append((f"{writes[addr]}={value}", u.reg_read(IP)))

    for addr in reads:
        vm.uc.hook_add(UC_HOOK_MEM_READ, read, begin=addr, end=addr)
    for addr in writes:
        vm.uc.hook_add(UC_HOOK_MEM_WRITE, write, begin=addr, end=addr)
    vm.uc.ctl_flush_tb()
    print("by-value" if previous else "borrowed", path or "reference")
    for tick, (event, length, tail) in enumerate(CASES, 1):
        rows.clear()
        result = vm.step(event, tick)
        check(result["outcome"] == "return", result["outcome"])
        labels = [name for name, _ in rows]
        push = f"len={length}"
        pos = labels.index(push)
        before = labels[:pos]
        check(
            before[0] == "tick" and before.count("tick") == 1 and "tag" in before, rows
        )
        check(set(before) <= {"tick", "tag", "value"}, rows)
        fields = ("tag",) if isinstance(event, str) else ("tag", "value")
        expected = (push, *(() if previous else fields), *tail)
        check(tuple(labels[pos:]) == expected, (event, rows, expected))
        print(event, *(f"{name}@{pc:#x}" for name, pc in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument(
        "--previous", type=Path, help="Also check the pre-change by-value recorder"
    )
    args = parser.parse_args()
    sequence()
    sequence(args.player)
    if args.previous:
        sequence(args.previous, True)
    print("PASS recorder event reads and length/state writes")


if __name__ == "__main__":
    main()
