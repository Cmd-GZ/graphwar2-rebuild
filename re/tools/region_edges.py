#!/usr/bin/env python3
"""Trace empty regions, growth and mutation reads in the supplied binaries."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from struct import pack, unpack
from unittest.mock import patch

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, arm64_const as arm

from crossarch_emu import MAGIC
from function_creation import OWNER, AndroidOracle, MachMachine, WindowsMachine
from guest_random import attach
from linux_oracle import _require as check
from normal_lifetime import Library
from player_machine import player_elf_machines
from normal_oracle import NormalOracle
from randomizer_rng import SITES
from region_buckets import (
    AndroidLibrary,
    CONSTANT,
    VALUE,
    exercise,
    originals,
    player_case,
)


def lengths():
    # Negative integer, both signs truncating to zero, and three capacity edges.
    normal = NormalOracle()
    for high, length in [
        (0x20, -3),
        (0x34, 0),
        (0x40, 0),
        (0x41, 1),
        (0x56, 4),
        (0x5D, 5),
        (0x72, 8),
        (0x7A, 9),
    ]:
        word = high << 56 | 1
        row = normal.sample(word)
        (z,) = unpack("<d", pack("<Q", row["bits"]))
        n = 10.0 + 5.0 * z
        check(int(n) == length and len(row["words"]) == 1, (high, n, row))
        if length == 0:
            check((n < 0) == (high == 0x34), (high, n))
        yield pack("<Q", word), max(length, 0)


def cases(samples, mode):
    # Direct region calls, followed by complete mutations. A non-None parent,
    # even an empty one, selects the outer mutation path.
    for pair, length in samples:
        for constants in [False, True] if length else [False]:
            data = pair
            want, reads, grows = [], [2], []
            for i in range(length):
                if i in (0, 4, 8) and constants:
                    data += pack("<IQ", 10, CONSTANT)
                    reads.extend((reads[-1] + 1, reads[-1] + 3))
                    want.append(17)
                else:
                    data += pack("<I", 17)
                    reads.append(reads[-1] + 1)
                    want.append(mode)
                if i in (0, 4, 8):
                    grows.append(({0: 64, 4: 128, 8: 256}[i], len(reads), reads[-1]))
            yield "region", None, data, want, reads, [0], grows

    high = pack("<I", 0x80000000)
    low = pack("<I", 0x7FFFFFFF)
    for parent in ([], [3, 4, 5]):
        yield "no_leaf", parent, high, parent, [1], [], []
    for pair, length in samples:
        if length:
            continue
        yield (
            "pad_xy",
            [],
            low + pair + pack("<I", 42),
            [mode],
            [1, 3, 4],
            [1],
            [(64, 3, 4)],
        )
        value = low + pair + pack("<IQ", 0, CONSTANT)
        yield "pad_const", [], value, [17], [1, 3, 4, 6], [1], [(64, 4, 6)]
        for n in (1, 19):
            parent = [14] * (n - 1) + [0]
            yield "short", parent, low + pair + bytes(16), parent, [1, 3, 5, 7], [1], []
    for n in (20, 21):
        parent = [14] * (n - 1) + [0]
        yield "skip", parent, low + bytes(16), parent, [1, 3, 5], [], []


def mutation(vm):
    if isinstance(vm, (Library, AndroidLibrary)):
        return vm.methods[1]
    if isinstance(vm, WindowsMachine):
        return vm.method(OWNER, "mutate_function", 0x2F820)
    if isinstance(vm, MachMachine):
        return vm.image.one(
            "<graphwarrust::math_function::FunctionRandomizer>::mutate_function"
        )
    return SITES["android" if isinstance(vm, AndroidOracle) else "linux"][1]


def invoke(vm, pc, dst, owner, parent):
    if isinstance(vm, AndroidOracle):
        vm.call(pc, (owner, parent), sret=dst, max_steps=1_000_000)
        check(vm.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC, "Android did not return")
    elif isinstance(vm, MachMachine) and vm.arm:
        vm.uc.reg_write(arm.UC_ARM64_REG_X8, dst)
        vm.invoke(pc, owner, parent)
    else:
        vm.invoke(pc, dst, owner, parent)


def measure(samples, label, vm, entry, getter, is_arm, *, scenarios=None):
    if scenarios is None:
        scenarios = cases
    pc = mutation(vm)
    regions, starts, ends, allocated = [], [], [], []

    def take(uc, *_):
        check(len(starts) == len(ends), "nested acquisition")
        starts.append(vm.rq(rng + 0x110))

    def drop(uc, kind, addr, size, value, *_):
        check((addr, size, value) == (rng, 8, 2), "wrong released count")
        check(len(starts) == len(ends) + 1, "unpaired release")
        ends.append(vm.rq(rng + 0x110))

    original = vm.alloc

    def allocate(size, *args):
        check(len(starts) == len(ends) and vm.rq(rng) == 2, "allocation before release")
        ptr = original(size, *args)
        allocated.append((size, len(ends), vm.rq(rng + 0x110), ptr))
        return ptr

    vm.uc.hook_add(UC_HOOK_CODE, take, begin=getter, end=getter)
    vm.uc.hook_add(
        UC_HOOK_CODE,
        lambda *_: regions.append(vm.rq(rng + 0x110)),
        begin=entry,
        end=entry,
    )
    rng, _ = attach(vm, getter, is_arm, bytes(32))
    vm.uc.hook_add(UC_HOOK_MEM_WRITE, drop, begin=rng, end=rng)
    dst, src, owner = vm.alloc(24), vm.alloc(24), vm.alloc(8)
    rows = []
    for mode in (0, 1):
        for role, parent, data, want, reads, calls, grows in scenarios(samples, mode):
            starts.clear()
            ends.clear()
            regions.clear()
            allocated.clear()
            vm.wq(owner, mode)
            ptr = vm.alloc(16 * len(parent)) if parent else 8
            if parent:
                vm.wr(ptr, b"".join(pack("<QQ", t, 0) for t in parent))
            capacity = len(parent or ())
            vm.wr(src, pack("<3Q", capacity, ptr, capacity))
            vm.wr(dst, b"\xcc" * 24)
            vm.wr(rng + 16, data.ljust(256, b"\xa5"))
            vm.wq(rng + 0x110, 0)
            with patch.object(vm, "alloc", allocate):
                if parent is None:
                    vm.invoke(entry, dst, mode)
                else:
                    invoke(vm, pc, dst, owner, src)
            key = role, mode, capacity, data.hex()
            cap, got, length = unpack("<3Q", vm.rd(dst, 24))
            check(
                starts == [0] + reads[:-1] and ends == reads, (key, starts, ends, reads)
            )
            check(vm.rq(rng) == 2 and vm.rq(rng + 0x110) == reads[-1], (key, "tail"))
            check(regions == calls, (key, regions, calls))
            heap = [row[:3] for row in allocated]
            check(heap == grows, (key, heap, grows))
            check(
                got == (allocated[-1][3] if allocated else ptr),
                (key, "returned buffer"),
            )
            want_cap = grows[-1][0] // 16 if grows else capacity
            check((cap, length) == (want_cap, len(want)), (key, cap, length))
            tags = [vm.rq(got + i * 16) for i in range(length)]
            check(tags == want, (key, tags, want))
            for i, tag in enumerate(tags):
                if tag == 17:
                    check(vm.rq(got + 16 * i + 8) == VALUE, (key, i, "constant"))
            rows.append((key, cap, tags, list(starts), list(ends), list(regions), heap))
    report(label, rows)
    return rows


def report(label, rows):
    check(len({r[0] for r in rows}) == 58, (label, "region case coverage"))
    roles = Counter(r[0][0] for r in rows)
    check(
        roles == dict(region=26, no_leaf=4, pad_xy=6, pad_const=6, short=12, skip=4),
        roles,
    )
    for group, want in [
        ("region", (26, 6, 152, 196, 26, 36)),
        ("mutation", (32, 2, 106, 168, 24, 12)),
    ]:
        part = [r for r in rows if (r[0][0] == "region") == (group == "region")]
        got = (
            len(part),
            sum(not r[2] for r in part),
            sum(len(r[4]) for r in part),
            sum(r[4][-1] for r in part),
            sum(len(r[5]) for r in part),
            sum(len(r[6]) for r in part),
        )
        check(got == want, (label, group, got, want))
        print(label, group, "rows/empty/handles/words/regions/grows", *got)


def negative(samples):
    # Replay a single original call with one deliberately wrong expectation.
    pool = list(cases(samples, 0))
    controls = [
        ("region", [], "grows", [(64, 1, 2)]),
        ("region", [17], "grows", [(64, 2, 3)]),
        (
            "region",
            [17, 0, 0, 0, 17, 0, 0, 0, 17],
            "grows",
            [(64, 3, 5), (128, 8, 11), (256, 12, 15)],
        ),
        ("short", [0], "reads", [1, 3]),
        ("skip", None, "calls", [1]),
        ("no_leaf", [], "reads", [1, 3]),
        ("pad_xy", [0], "tags", [1]),
    ]
    for role, tags, field, wrong in controls:
        row = list(
            next(r for r in pool if r[0] == role and (tags is None or r[3] == tags))
        )
        index = {"tags": 3, "reads": 4, "calls": 5, "grows": 6}[field]
        expected = row[index]
        check(wrong != expected, (role, field, "unchanged control"))
        row[index] = wrong
        label, *args = next(originals())
        check(label == "linux", "Linux control image")
        key = role, 0, len(row[1] or ()), row[2].hex()
        try:
            measure(
                samples,
                label,
                *args,
                scenarios=lambda _, mode: [row] if mode == 0 else [],
            )
        except AssertionError as error:
            fields = error.args[0]
            check(
                fields[0] == key and fields[-2:] == (expected, wrong),
                (role, field, fields),
            )
        else:
            raise AssertionError((role, field, "accepted mismatched trace"))
    print("rejected", len(controls), "region and mutation controls")


def main():
    ap = ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument(
        "--library",
        action="append",
        type=Path,
        default=[],
        help="check region and mutation results without assuming a vector initialization order",
    )
    ap.add_argument("--previous", action="append", type=Path, default=[])
    ap.add_argument("--player", action="append", type=Path, default=[])
    ap.add_argument("--negative", action="store_true")
    opts = ap.parse_args()
    if not __debug__:
        ap.error("run with assertions enabled")
    if opts.previous and not opts.player:
        ap.error("require --player when using --previous")
    if not opts.library and not opts.player:
        ap.error("require --library or --player")
    machines = player_elf_machines(opts.library, opts.previous, opts.player)
    samples = list(lengths())
    labels = []
    truth = None
    for label, *args in originals():
        labels.append(label)
        rows = measure(samples, label, *args)
        if truth is None:
            truth = rows
        check(truth == rows, label)
    check(
        sorted(labels)
        == ["android", "linux", "macos-arm64", "macos-x86_64", "windows"],
        labels,
    )
    if opts.negative:
        negative(samples)
    for path, machine in machines.items():
        if path not in opts.library:
            # Check the requested role in a fresh VM before attaching the boundary probes.
            exercise(
                *player_case(path, machine),
                previous=path in opts.previous,
                controls=True,
            )
        rows = measure(samples, *player_case(path, machine))
        check(rows == truth, path)


if __name__ == "__main__":
    main()
