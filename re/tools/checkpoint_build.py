#!/usr/bin/env python3
"""Trace the two checkpoint vectors during the Linux and Android replay constructor.

Both allocators are emulated. The guest runs collection, RawVec growth, sort and
dedup on synthetic 80-byte event projections. No event payload is dispatched.
"""

import argparse
import hashlib
from pathlib import Path
import struct
import subprocess

import capstone as cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
import unicorn.arm64_const as a64

from crossarch_emu import A64
from linux_oracle import REF_DIR
from player_machine import Machine, DI, SI, IP

ELF = REF_DIR / "game/libgraphwarrust.so"
ARM = REF_DIR / "steam/android-2.0.60/libgraphwarrust.so"
SHA_ARM = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
HI = 1 << 63
MASK = 0xFFFF_FFFF


def scenarios():
    # A final ignored event isolates its two uses from normal state checks.
    yield "empty", []
    yield "one", [("i", 0)]
    yield "out_of_order", [("i", 50), ("i", 7)]
    yield "execute_last", [("e", 27)]
    yield "wait_last", [("w", 27)]
    yield "blast_last", [("b", MASK)]
    yield (
        "mixed",
        [
            ("w", 22),
            ("b", MASK - 6),
            ("e", 0),
            ("i", 33),
            ("s", 14),
            ("w", 22),
            ("a", 80),
            ("e", 22),
            ("b", 13),
            ("i", 22),
        ],
    )
    for total in (2, 4, 5, 9, 17, 20, 21, 32, 33, 64, 65, 131):
        rows = []
        for k in range(total - 1):
            rows += [
                ("w", (11 * k + 17) % 23),
                ("e" if k % 3 else "b", (39 * k + 4) % 32),
            ]
        yield f"both{total}", rows + [("i", 3)]
    yield "only_clips", [("w", k // 2) for k in range(30)]
    yield "only_normal", [("e", -k & MASK) for k in range(30)]


def project(rows, reads):
    buf = bytearray(len(rows) * 80)
    expected = []
    tables = ([], [])
    caps = [0, 0]

    def push(j, tick):
        if len(tables[j]) == caps[j]:
            expected.append(("grow", int(j), caps[j]))
            caps[j] = max(4, caps[j] * 2)
        tables[j].append(tick)

    for i, (kind, value) in enumerate(rows):
        base = 80 * i
        tag = 30 if kind in "ews" else 44 if kind in "ba" else 1
        struct.pack_into("<Q", buf, base, HI + tag)
        expected.append((i, 0, 8))
        tick = value
        if tag == 30:
            buf[base + 8] = dict(e=5, w=2, s=1)[kind]
            expected.append((i, 8, 1))
            if kind in "ew":
                expected.append((i, 72, 4))
                push(kind == "w", tick)
        if tag == 44:
            struct.pack_into("<IB", buf, base + 28, value, kind == "a")
            expected.append((i, 32, 1))
            if kind == "b":
                expected.append((i, 28, 4))
                push(0, (value + 9) & MASK)
            tick = 600 + i
        struct.pack_into("<I", buf, base + 72, tick)
    if rows:
        for j in range(2):
            if j == 0 or reads == 2:
                expected.append((len(rows) - 1, 72, 4))
            push(j, tick)
    return bytes(buf), expected, tables, caps


def lookup(vm, path, arm):
    if path == ELF:
        assert vm.rq(0x9BAC98) == 0x3C2530
        start, n = 0x3D6D70, 0x4F3
    else:
        symbol = "::GraphwarReplayPlayer::new" if path == ARM else "::GraphwarReplayPlayer>::new"
        text = subprocess.check_output(["nm", "-CS", "--defined-only", path], text=True)
        ((start, n),) = [
            (int(s[0], 16), int(s[1], 16))
            for line in text.splitlines()
            if len(s := line.split(None, 3)) == 4 and s[-1].endswith(symbol)
        ]
    md = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM) if arm else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    md.detail = True
    calls = []
    for ins in md.disasm(vm.rd(start, n), start):
        if ins.mnemonic not in ("call", "bl"):
            continue
        op = ins.operands[0]
        if arm or op.type == X86_OP_IMM:
            target = op.imm
        else:
            assert op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP
            target = vm.rq(ins.address + ins.size + op.mem.disp)
        calls.append(target)
    grow, sort = calls[0], calls[5]
    assert grow != sort and calls[:7] == [grow] * 5 + [sort] * 2
    if path == ELF:
        assert (grow, sort) == (0x82FE80, 0x460860)
    if path == ARM:
        assert (grow, sort) == (0x6238BC, 0x3ECA28)
    return start, grow, sort


def exercise(path, reads):
    with path.open("rb") as f:
        machine = struct.unpack_from("<H", f.read(20), 18)[0]
    assert machine in (183, 62)
    arm = machine == 183
    if arm:
        vm = A64(str(path))
        digest = hashlib.sha256(vm.data).hexdigest()
        if path == ARM:
            assert digest == SHA_ARM
        print("Android", digest)
        arg1, arg2, ip = a64.UC_ARM64_REG_X0, a64.UC_ARM64_REG_X1, a64.UC_ARM64_REG_PC
    else:
        vm = Machine(path, reference=path == ELF)
        arg1, arg2, ip = DI, SI, IP
    entry, grow, sort = lookup(vm, path, arm)
    data, header, out = vm.alloc(280 * 80), vm.alloc(24), vm.alloc(96)
    numbers = [0, 0, 0, 0]

    def words(p, n):
        return list(struct.unpack(f"<{n}I", vm.rd(p, n * 4))) if n else []

    def observe_input(u, access, addr, size, *_):
        assert access == UC_MEM_READ
        i, off = divmod(addr - data, 80)
        trace.append((i, off, size))
        if case == "one":
            witness.append(("read", hex(u.reg_read(ip))))

    def observe_grow(u, *args):
        p = u.reg_read(arg1)
        n = vm.rq(p)
        assert n == vm.rq(p + 16)
        assert (not n and vm.rq(p + 8) == 4) or n >= 4
        trace.append(("grow", p, n))
        assert p not in grows or grows[p][-1] < n
        grows.setdefault(p, []).append(n)
        if case == "one":
            witness.append(("grow", hex(p)))

    def observe_sort(u, *args):
        ptr, n = u.reg_read(arg1), u.reg_read(arg2)
        (owner,) = [p for p in grows if vm.rq(p + 8) == ptr]
        assert n == vm.rq(owner + 16) and n > 20
        assert words(ptr, n) == sort_inputs[len(sorted_slots)]
        if sorted_slots:
            p = sorted_slots[0]
            # Normal table has been deduplicated before the other sort.
            done = sorted(set(tables[0]))
            assert vm.rq(p + 16) == len(done) and words(vm.rq(p + 8), len(done)) == done
        sorted_slots.append(owner)

    def observe_state(u, access, addr, size, *_):
        written.update(range(addr - out, addr - out + size))
        if case == "one":
            stores.append(addr - out)

    u = vm.uc
    u.hook_add(
        UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
        observe_input,
        begin=data,
        end=data + 280 * 80 - 1,
    )
    u.hook_add(UC_HOOK_MEM_WRITE, observe_state, begin=out, end=out + 95)
    u.hook_add(UC_HOOK_CODE, observe_grow, begin=grow, end=grow)
    u.hook_add(UC_HOOK_CODE, observe_sort, begin=sort, end=sort)
    for case, rows in scenarios():
        raw, expected, tables, caps = project(rows, reads)
        assert len(rows) < 280
        sort_inputs = [t for t in tables if len(t) > 20]
        vm.wr(data, raw + b"\xcc" * 80)
        incoming = struct.pack("<QQQ", len(rows) + 1 if rows else 0, data if rows else 8, len(rows))
        vm.wr(header, incoming)
        vm.wr(out, b"\x55" * 96)
        trace, grows, sorted_slots, written, witness, stores = [], {}, [], set(), [], []
        if arm:
            vm.call(entry, [header], sret=out, max_steps=1_000_000)
        else:
            returned = vm.invoke(entry, out, header)
            assert returned == out
        if case == "one":
            print("Single event", witness, "state stores", stores)
        assert vm.rd(data, len(raw) + 80) == raw + b"\xcc" * 80
        assert written == set(range(8)) | set(range(16, 92)), (case, sorted(written))
        assert vm.rq(out) == 0 and vm.rd(out + 88, 4) == bytes(4)
        assert vm.rd(out + 8, 8) == b"\x55" * 8 and vm.rd(out + 92, 4) == b"\x55" * 4
        assert vm.rd(out + 16, 24) == incoming
        assert vm.rd(header, 24) == incoming
        assert len(grows) == (2 if rows else 0)
        slots, indexes = [], {}
        for j, full in enumerate(tables):
            cap, ptr, n = struct.unpack("<3Q", vm.rd(out + 40 + j * 24, 24))
            unique = sorted(set(full))
            assert n == len(unique) and words(ptr, n) == unique
            if not full:
                assert (cap, ptr) == (0, 4)
                continue
            (p,) = [p for p in grows if vm.rq(p + 8) == ptr]
            assert cap == caps[j] and p not in indexes
            indexes[p] = j
            if len(full) > 20:
                slots.append(p)
        assert sorted_slots == slots
        timeline = [(a, indexes[b] if a == "grow" else b, n) for a, b, n in trace]
        assert timeline == expected, (case, timeline[-10:], expected[-10:])
        numbers[0] += 1
        numbers[1] += len(rows)
        numbers[2] += sum(map(len, grows.values()))
        numbers[3] += len(slots)
    print(
        "entry, grow, sort",
        *(hex(x) for x in (entry, grow, sort)),
        "reads",
        reads,
        "cases, events, grows, ipnsorts",
        numbers,
    )
    assert numbers == [21, 870, 115, 14]
    return numbers


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--player",
        type=Path,
        action="append",
        default=[],
        help="one shared terminal tick load",
    )
    parser.add_argument(
        "--reload",
        type=Path,
        action="append",
        default=[],
        help="one terminal tick load per table",
    )
    parser.add_argument(
        "--negative", action="store_true", help="reject a second load on both originals"
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    for image in args.player + args.reload:
        if image.resolve(strict=True) in (ELF.resolve(), ARM.resolve()):
            parser.error("player argument points to a reference")
    baseline = exercise(ELF, 1)
    got = exercise(ARM, 1)
    assert got == baseline
    if args.negative:
        for ref in (ELF, ARM):
            try:
                exercise(ref, 2)
            except AssertionError as exc:
                case, got, want = exc.args[0]
                assert case == "one"
                assert got == [(0, 0, 8), (0, 72, 4), ("grow", 0, 0), ("grow", 1, 0)]
                assert want == got[:3] + [(0, 72, 4)] + got[3:]
                print("Rejected second tick load", ref.parent.name)
            else:
                raise AssertionError("missed second-load negative control")
    for image in args.player:
        got = exercise(image, 1)
        assert got == baseline
    for image in args.reload:
        got = exercise(image, 2)
        assert got == baseline
    if not args.player:
        print("SKIP single-read player: no library")
