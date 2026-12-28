#!/usr/bin/env python3
"""Enumerate every selector residue with a one-token length in the supplied binaries."""

import argparse
import hashlib
import subprocess
from collections import Counter
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, arm64_const as a, x86_const as x

from crossarch_emu import A64, MAGIC
from function_creation import OWNER
from guest_random import attach
from linux_oracle import LinuxOracle, _require as check
from macos_closures import direct_calls
from macos_machine import MachMachine, mac_imports
from macos_symbols import images
from module_container_oracle import AndroidOracle
from normal_lifetime import Library
from player_machine import player_elf_machines
from randomizer_rng import METHODS, SITES, THREAD
from windows_machine import WindowsMachine

LENGTH = 0x4400000000000001
CONSTANT = 0x6000000000000001
VALUE = 0xC022A2DCAC7FC4D0
SELECTORS = [*range(85), *range(0xFFFFFFAA, 1 << 32)]
CASES = [(mode, s) for mode in (0, 1) for s in SELECTORS]


class AndroidLibrary(A64):
    """Player ARM64 methods use x8 for the returned Vec, including the direct region call."""

    def __init__(self, path):
        super().__init__(path)
        self.sha = hashlib.sha256(self.data).hexdigest()
        names = {}
        for line in subprocess.check_output(
            ["nm", "-nC", "--defined-only", path], text=True
        ).splitlines():
            addr, kind, name = line.split(None, 2)
            if kind in ("t", "T"):
                names.setdefault(name, set()).add(int(addr, 16))
        check(path.read_bytes() == self.data, ("player changed", path))

        def one(name):
            hits = names.get(name, set())
            check(len(hits) == 1, ("missing or ambiguous player symbol", name, hits))
            return next(iter(hits))

        owner = "<gw2_rebuild::math_function::FunctionRandomizer>"
        self.methods = [one(f"{owner}::{method}") for method in METHODS]
        self.getter = one(THREAD)
        check(len({*self.methods, self.getter}) == 5, "aliased player symbols")

    def invoke(self, pc, dst, *args):
        check(pc in (self.methods[1], self.methods[3]), "unexpected Vec method")
        self.call(pc, args, sret=dst, max_steps=1_000_000)
        check(
            self.uc.reg_read(a.UC_ARM64_REG_PC) == MAGIC,
            "Android player did not return",
        )


def player_case(path, machine):
    check(machine in (62, 183), "expected Linux x86-64 or Android ARM64")
    vm = AndroidLibrary(path) if machine == 183 else Library(path)
    return vm.sha[:12], vm, vm.methods[3], vm.getter, machine == 183


def originals():
    yield "linux", LinuxOracle(), SITES["linux"][3], SITES["linux"][-1], False
    yield "android", AndroidOracle(), SITES["android"][3], SITES["android"][-1], True
    vm = WindowsMachine()
    vm.memory_imports()
    entry = vm.method(OWNER, "create_random_region", 0x30490)
    yield "windows", vm, entry, vm.pe.image_base + 0x4AFC20, False
    for image in images().values():
        entry = image.one(
            "<graphwarrust::math_function::FunctionRandomizer>::create_random_region"
        )
        calls = [target for _, target in direct_calls(image, entry)]
        check(calls.count(calls[0]) == 3, "three thread RNG call sites")
        vm = MachMachine(image)
        mac_imports(vm)
        yield "macos-" + image.arch, vm, entry, calls[0], image.arch == "arm64"


def expect(mode, word):
    for stop, tag in [
        (11, 17),
        (17, 0),
        (21, mode),
        (31, 3),
        (36, 4),
        (47, 6),
        (54, 7),
        (56, 8),
        (57, 9),
        (58, 10),
        (59, 11),
        (65, 12),
        (72, 13),
        (79, 14),
        (84, 15),
        (85, 16),
    ]:
        if word % 85 < stop:
            return (
                (tag, VALUE, 4, 1, (2, 3, 5))
                if tag == 17
                else (tag, None, 4, 1, (2, 3))
            )
    raise AssertionError(word)


def compare(label, rows):
    check(list(rows) == CASES, (label, "case coverage"))
    for case, actual in rows.items():
        wanted = expect(*case)
        check(actual == wanted, (label, "mismatch", case, actual, wanted))


def vector_sites(stores, rng, ptr, acquisitions, previous):
    # Identify this local by its relocation to the returned heap allocation,
    # plus the adjacent updates of capacity and length.
    cols = {}
    for addr, value, nget, ndrop, pc in stores:
        cols.setdefault(addr, []).append((value, nget, ndrop, pc))
    found = []
    for addr, writes in cols.items():
        cap = cols.get(addr - 8, ())
        length = cols.get(addr + 8, ())
        # Older 1.96 builds reuse the length distribution (10.0, 5.0)
        # as capacity and pointer once its sample has returned.
        if cap and cap[0][0:3] == (0x4024000000000000, 0, 0):
            if writes[0][0:3] != (0x4014000000000000, 0, 0):
                continue
            cap, writes = cap[1:], writes[1:]
        # The older 1.99 ordinary player reuses the temporary handle.
        elif cap and cap[0][0:3] == (rng, 1, 0):
            cap = cap[1:]
        if [v[0] for v in writes] != [8, ptr]:
            continue
        if [v[0] for v in cap] == [0, 4] and [v[0] for v in length] == [0, 1]:
            found.append((cap, writes, length))
    check(len(found) == 1, ("ambiguous region vector", found))
    (triple,) = found
    init = int(previous)
    for empty, grown in triple:
        check(empty[1:3] == (init, init), ("initializer order", empty, previous))
        check(grown[1:3] == (acquisitions, acquisitions), ("growth order", grown))
    return tuple(v[3] for pair in triple for v in pair)


def exercise(label, vm, entry, getter, arm, previous=False, controls=False):
    # Real per-call draws from a prefilled 64-word buffer. No refill occurs.
    sp = a.UC_ARM64_REG_SP if arm else x.UC_X86_REG_RSP
    ip = a.UC_ARM64_REG_PC if arm else x.UC_X86_REG_RIP
    starts, opens, releases, stores = [], [], [], []

    def start(uc, *_):
        starts.append(uc.reg_read(sp))

    def acquire(uc, *_):
        opens.append(len(releases))
        check(len(opens) == len(releases) + 1, (label, "nested getter"))

    def stack_write(uc, access, addr, size, value, *_):
        if size == 8 and starts and starts[0] - 0x200 <= addr < starts[0]:
            stores.append((addr, value, len(opens), len(releases), uc.reg_read(ip)))

    vm.uc.hook_add(UC_HOOK_CODE, start, begin=entry, end=entry)
    vm.uc.hook_add(UC_HOOK_CODE, acquire, begin=getter, end=getter)
    vm.uc.hook_add(UC_HOOK_MEM_WRITE, stack_write)
    rng, _ = attach(vm, getter, arm, bytes(32))
    dst = vm.alloc(24)
    sites = set()

    def release(uc, access, addr, size, value, *_):
        check(addr == rng and size == 8 and value == 2, (label, "reference count"))
        releases.append(vm.rq(rng + 0x110))

    vm.uc.hook_add(UC_HOOK_MEM_WRITE, release, begin=rng, end=rng)
    rows = {}
    for mode, word in CASES:
        starts.clear()
        opens.clear()
        releases.clear()
        stores.clear()
        vm.wr(dst, bytes(24))
        payload = struct.pack("<QIQ", LENGTH, word, CONSTANT)
        vm.wr(rng + 16, payload.ljust(256, b"\x00"))
        vm.wq(rng + 0x110, 0)
        vm.invoke(entry, dst, mode)
        check(vm.rq(rng) == 2, (label, "final count"))
        cap, ptr, n = struct.unpack("<3Q", vm.rd(dst, 24))
        check(n == 1 and cap >= n, (label, "length", n, cap))
        check(
            releases and vm.rq(rng + 0x110) == releases[-1], (label, "trailing draws")
        )
        check(
            len(starts) == 1 and len(opens) == len(releases), (label, "unpaired getter")
        )
        sites.add(vector_sites(stores, rng, ptr, len(opens), previous))
        if controls and not rows:
            try:
                vector_sites(stores, rng, ptr, len(opens), not previous)
            except AssertionError as error:
                check(error.args[0][0] == "initializer order", error)
            else:
                raise AssertionError((label, "opposite order accepted"))
        tag = vm.rq(ptr)
        rows[mode, word] = (
            tag,
            vm.rq(ptr + 8) if tag == 17 else None,
            cap,
            n,
            tuple(releases),
        )
    compare(label, rows)
    check(len(sites) == 1, (label, "varying local", sites))
    (pcs,) = sites
    print(
        label,
        ("after" if previous else "before"),
        "first draw",
        "empty",
        *(hex(ip) for ip in pcs[::2]),
        "grown",
        *(hex(ip) for ip in pcs[1::2]),
    )
    print(
        label,
        hex(entry),
        "calls",
        len(rows),
        "constants",
        sum(r[0] == 17 for r in rows.values()),
        "handles",
        sum(len(r[-1]) for r in rows.values()),
        "words",
        sum(r[-1][-1] for r in rows.values()),
        "y tags",
        Counter(m for (m, _), r in rows.items() if r[0] == 1),
    )
    return rows


def negative(rows):
    for case, index, wrong in [
        ((1, 17), 0, 0),
        ((0, 20), 0, 1),
        ((0, 84), 0, 15),
        ((0, 0xFFFFFFFF), 1, VALUE ^ 1),
        ((0, 0xFFFFFFAA), 2, 1),
        ((1, 10), 3, 2),
        ((0, 0), 4, (2, 5)),
        ((1, 14), 4, (1, 3)),
        ((1, 37), 4, (2, 3, 5)),
    ]:
        row = list(rows[case])
        row[index] = wrong
        changed = dict(rows)
        changed[case] = tuple(row)
        try:
            compare("control", changed)
        except AssertionError as error:
            check(error.args[0][:3] == ("control", "mismatch", case), error)
        else:
            raise AssertionError((case, index, "unexpected success"))
    print("rejected 9 controls")


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--previous", type=Path, action="append", default=[])
    ap.add_argument("--player", type=Path, action="append", required=True)
    ap.add_argument("--negative", action="store_true")
    args = ap.parse_args()
    if not __debug__:
        ap.error("keep assertions enabled for upstream probes")
    machines = player_elf_machines(args.previous, args.player)
    expected = set(range(85)) | {0xFFFFFFFF - i for i in range(86)}
    check(
        len(CASES) == 342 and set(CASES) == {(m, s) for m in (0, 1) for s in expected},
        "selector matrix",
    )
    truth = None
    labels = []
    for label, *case in originals():
        labels.append(label)
        rows = exercise(label, *case, controls=args.negative)
        if truth is None:
            truth = rows
        check(rows == truth, label)
    check(
        sorted(labels)
        == ["android", "linux", "macos-arm64", "macos-x86_64", "windows"],
        labels,
    )
    if args.negative:
        negative(truth)
    for previous, paths in ((True, args.previous), (False, args.player)):
        for path in paths:
            rows = exercise(
                *player_case(path, machines[path]),
                previous=previous,
                controls=args.negative,
            )
            check(rows == truth, path)
    if args.negative:
        print(
            "rejected opposite initializer order in",
            len(labels) + len(args.previous) + len(args.player),
            "images",
        )


if __name__ == "__main__":
    main()
