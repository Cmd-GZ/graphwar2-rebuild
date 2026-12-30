#!/usr/bin/env python3
"""Compare Android turn construction, including inactive storage and the two captures.

Run from GraphwarTurnManager::new through its first return on the normal path.
Stub allocation, hash-key TLS and registration at their actual targets. The
inactive word is guest memory only. --previous explicitly expects both zeros.
"""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
import subprocess
from unittest import TestCase

from capstone import CS_OP_IMM
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn import arm64_const as a

from crossarch_emu import A64, MAGIC, SO_ANDROID
from linux_oracle import _require as check
from module_container_oracle import AndroidOracle
from player_machine import player_elf_machines, rustc_196
from turn_timer_init import SITES, STEPS, instructions

PC, SP, LR, X = a.UC_ARM64_REG_PC, a.UC_ARM64_REG_SP, a.UC_ARM64_REG_X30, a.UC_ARM64_REG_X0
OWNER = "::graphwar_turn_manager::GraphwarTurnManager"
SHIM = "__rustc::__rust_no_alloc_shim_is_unstable_v2"
ALLOC = "__rustc::__rust_alloc"
EVENTS = (b"new_connection_event", b"entity_removed_event")
MUT = (1 << 64) - 1


def symbols(path):
    lines = subprocess.check_output(["nm", "-SC", "--defined-only", path], text=True)
    result = {}
    for line in lines.splitlines():
        fields = line.split(None, 3)
        if len(fields) == 4 and fields[2].lower() == "t":
            result.setdefault(int(fields[0], 16), set()).add((fields[3], int(fields[1], 16)))
    return result


def body(m, start, low):
    """Mask only BL and ADRP destinations and the listed low 12-bit address parts."""
    calls, buf = {}, bytearray()
    for ins in instructions(m, True, start):
        pos = ins.address - start
        word = int.from_bytes(ins.bytes, "little")
        if ins.mnemonic == "bl":
            check(ins.operands[0].type == CS_OP_IMM)
            calls[pos] = ins.operands[0].imm
            word &= ~0x03FFFFFF
        elif ins.mnemonic == "adrp":
            word &= ~0x60FFFFE0
        elif pos in low:
            check(ins.mnemonic == low[pos])
            word &= ~0x003FFC00
        buf += pack("<I", word)
    check(ins.mnemonic == "ret")
    return calls, bytes(buf)


class Constructor:
    def __init__(self, path, reference=None, previous=False):
        original = reference is None
        self.m = AndroidOracle() if original else A64(path)
        table = symbols(path)
        check(self.m.data == path.read_bytes(), "library changed")
        crate = "graphwarrust" if original else "gw2_rebuild"
        base = crate + OWNER
        [(self.ctor, name)] = [
            (p, n) for p, fs in table.items() for n, _ in fs if n in (base + "::new", f"<{base}>::new")
        ]
        legacy = not name.startswith("<")
        if legacy:
            check(rustc_196(path), "unverified legacy compiler")
        owner = name.removesuffix("::new")
        outer, self.new = body(self.m, self.ctor, dict.fromkeys((0x7C, 0x84, 0xD0, 0xD8), "add"))
        self.cyclic = outer[0x20]
        if original:
            check((self.ctor, self.cyclic) == SITES["android"][:2] and legacy)
        expected = (
            "alloc::rc::Rc<T,A>::new_cyclic_in"
            if legacy
            else (
                f"<alloc::rc::Rc<core::cell::RefCell<{base}>>>::new_cyclic_in::<{name}::{{closure#0}}>"
            )
        )
        check((name, 396) in table[self.ctor])
        check((expected, 420 if previous else 444) in table[self.cyclic], "cyclic owner or size")
        inner, self.helper = body(self.m, self.cyclic, {0x40: "ldr", 0x88 if previous else 0x58: "add"})
        check((len(self.new), len(self.helper)) == (268, 264 if previous else 288))
        if not original:
            check(self.new == reference.new, "normalized manager differs")
            if not previous:
                check(self.helper == reference.helper, "normalized helper differs")
        self.previous = previous
        self.targets = {}
        sub = crate + "::graphwar_event_handler::GraphwarEventHandler"
        sub = (sub if legacy else f"<{sub}>") + "::subscribe_to_event"
        keys = (
            "core::ops::function::FnOnce::call_once"
            if legacy
            else (
                "<<std::hash::random::RandomState>::new::KEYS::{closure#0} as core::ops::function::FnOnce<"
                "(core::option::Option<&mut core::option::Option<core::cell::Cell<(u64, u64)>>>,)>>::call_once"
            )
        )
        delta = 24 if previous else 0
        self.delta = delta
        for pc, entries, names in [
            (
                self.ctor,
                outer,
                {
                    0x20: expected,
                    0x5C: SHIM,
                    0x68: ALLOC,
                    0x90: sub,
                    0xB0: SHIM,
                    0xBC: ALLOC,
                    0xE4: sub,
                },
            ),
            (
                self.cyclic,
                inner,
                {0x20: SHIM, 0x2C: ALLOC, 0x4C: keys, 0xB8 - delta: SHIM, 0xC4 - delta: ALLOC},
            ),
        ]:
            check(entries.keys() == names.keys(), entries)
            for off, target in entries.items():
                check(names[off] in {n for n, _ in table[target]}, (hex(pc + off), names[off]))
                check(self.targets.setdefault(names[off], target) == target)
        self.sub, self.keys = outer[0x90], inner[0x4C]
        self.alloc, self.shim = outer[0x68], outer[0x5C]
        prefix = owner + "::subscribe_to_events_event_handler::"
        self.callbacks = []
        # Legacy names need sizes to distinguish the two entries. v0 also names the index.
        allow_body = not legacy and rustc_196(path)
        spans = []
        for i in range(2):
            cb = prefix + ("{{closure}}" if legacy else f"{{closure#{i}}}")
            if allow_body:
                [(entry, size)] = [(p, k) for p, fs in table.items() for n, k in fs if n == cb]
                spans.append(size)
            else:
                [entry] = [p for p, fs in table.items() if (cb, (44, 48)[i]) in fs]
            self.callbacks.append(entry)
        if allow_body:
            check(spans in ([44, 48], [324, 324]), ("v0 callback sizes", spans))
        print(
            sha256(self.m.data).hexdigest(),
            "legacy" if legacy else "v0",
            hex(self.ctor),
            hex(self.cyclic),
        )

    def run(self, marker, shift=0):
        m, old = self.m, self.previous
        u = m.uc
        reg = u.reg_read
        entry = m.alloc(512) + 384
        frame = entry - 64 - (0xD0 if old else 0xF0)
        keys, rc, arc, *boxes = [m.alloc(n) for n in (16, 56, 128, 8, 8)]
        tag = 0x58 if old else 0x78
        m.wr(frame, b"\xa5" * (entry - frame))
        m.wr(frame + (tag + 4 if old else 0x1C) + shift, pack("<I", marker))
        m.wr(arc, b"\x55" * 128)
        m.wr(keys, pack("<QQ", 12345, 67890))
        captures, allocs, trace, writes, calls = [], [], [], [], []
        for i, arg in enumerate((0x8000, 0x9000, 0xA000)):
            u.reg_write(X + i, arg)
        u.reg_write(SP, entry)
        u.reg_write(LR, MAGIC)

        def call(uc, pc, size, _):
            if pc == self.cyclic:
                check(reg(LR) == self.ctor + 0x24 and reg(SP) == entry - 64)
                check((reg(X), reg(X + 1)) == (0x9000, 0xA000))
                calls.append(pc)
                return
            if pc not in self.targets.values():
                return
            calls.append(pc)
            ret = 0
            if pc == self.alloc:
                ret = (rc, arc, *boxes)[len(allocs)]
                allocs.append((reg(X), reg(X + 1)))
            elif pc == self.keys:
                check(reg(X) == 0)
                ret = keys
            elif pc == self.sub:
                i = len(captures)
                check(reg(X) == 0x8000 and reg(X + 2) == 20)
                check(m.rd(reg(X + 1), 20) == EVENTS[i])
                check(reg(X + 3) == boxes[i] and m.rq(boxes[i]) == rc)
                vt = reg(X + 4)
                check((m.rq(vt + 8), m.rq(vt + 16), m.rq(vt + 32)) == (8, 8, self.callbacks[i]))
                check((m.rq(rc + 8), m.rq(rc + 16)) == (3 + i, MUT))
                captures.append(vt)
            else:
                check(pc == self.shim)
            uc.reg_write(X, ret)
            uc.reg_write(PC, reg(LR))

        def memory(uc, kind, pos, width, value, _):
            pc, read = reg(PC), kind == UC_MEM_READ
            if arc <= pos < arc + 128:
                check(not read and pos + width <= arc + 120, "Arc bounds")
                writes.extend(range(pos - arc, pos - arc + width))
            for start, length, field in (
                (frame + tag, 8, "temp"),
                (arc + 56, 8, "arc"),
                (frame + 0x1C, 0 if old else 4, "scratch"),
                (rc + 16, 8, "loan"),
            ):
                if length and pos < start + length and start < pos + width:
                    trace.append(
                        (
                            field,
                            read,
                            pos - start,
                            width,
                            pc - (self.ctor if self.ctor <= pc < self.ctor + 396 else self.cyclic),
                        )
                    )

        code = u.hook_add(UC_HOOK_CODE, call)
        mem = u.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, memory)
        try:
            u.emu_start(self.ctor, MAGIC, count=256)
        finally:
            u.hook_del(code)
            u.hook_del(mem)
        check(reg(PC) == MAGIC and reg(SP) == entry and reg(X) == rc, "manager return")
        check(
            calls
            == [self.cyclic, self.shim, self.alloc, self.keys, self.shim, self.alloc]
            + [self.shim, self.alloc, self.sub] * 2,
            calls,
        )
        check(allocs == [(56, 8), (120, 8), (8, 8), (8, 8)] and len(set(captures)) == 2)
        d = self.delta
        wanted = (
            [("temp", False, 0, 8, 0x68)]
            if old
            else [
                ("scratch", True, 0, 8, 0x90),
                ("temp", False, 0, 4, 0xA0),
                ("temp", False, 4, 8, 0xAC),
            ]
        )
        wanted.extend(
            [
                ("loan", False, 0, 8, 0xD8 - d),
                ("temp", True, 0, 8, 0xF8 - d),
                ("arc", False, 0, 8, 0x100 - d),
                ("loan", True, 0, 8, 0x24),
                ("loan", False, 0, 8, 0x3C),
                ("loan", True, 0, 8, 0xE8),
                ("loan", False, 0, 8, 0xF4),
            ]
        )
        check(trace == wanted, ("deadline or loan trace", trace))
        check(unpack("<7Q", m.rd(rc, 56)) == (1, 4, 0, rc, 0x9000, 0xA000, arc))
        check(sorted(writes) == list(range(120)) and m.rq(arc + 120) == 0x5555555555555555)
        check(m.rq(keys) == 12346 and m.rq(keys + 8) == 67890)
        check(unpack("<QQIB", m.rd(arc, 21)) == (1, 1, 0, 0))
        check(unpack("<4Q", m.rd(arc + 24, 32)) == (0, 4, 0, 0))
        check(m.rq(m.rq(arc + 64)) == MUT)
        check(unpack("<5QB", m.rd(arc + 72, 41)) == (0, 0, 0, 12345, 67890, 0))
        expected = 0 if old else (0xA5A5A5A5 if shift else marker)
        check(unpack("<II", m.rd(arc + 56, 8)) == (0, expected), "inactive words")
        return expected

    def negatives(self):
        """Replace individual writes only in the private emulator."""
        flag = self.cyclic + (0x68 if self.previous else 0xA0)
        for pc in (flag, self.cyclic + 0x100 - self.delta, self.ctor + 0xF4):
            original = self.m.rd(pc, 4)
            try:
                self.m.wr(pc, pack("<I", 0xD503201F))
                self.m.uc.ctl_flush_tb()
                with TestCase().assertRaisesRegex(AssertionError, "deadline or loan trace"):
                    self.run(0x12345678)
            finally:
                self.m.wr(pc, original)
                self.m.uc.ctl_flush_tb()
            print("rejected missing store", hex(pc))


def main():
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, action="append", required=True)
    p.add_argument("--previous", type=Path, action="append", default=[])
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    players = player_elf_machines(args.player, args.previous)
    check(set(players.values()) == {183}, "expected Android AArch64 libraries")
    if not args.previous:
        print("SKIP previous explicit two-word build")
    ref = Constructor(Path(SO_ANDROID))
    check(tuple(ref.cyclic + n for n in (0x90, 0xA0, 0xAC, 0xF8, 0x100)) == STEPS["android"])
    for path in [None, *players]:
        subject = ref if path is None else Constructor(path, ref, path in args.previous)
        markers = [subject.run(n) for n in (0, 1, 0x12345678, 0xFFFFFFFF)]
        adjacent = [subject.run(0x12345678, delta) for delta in (-4, 4)]
        print("payloads", list(map(hex, markers)), "adjacent", list(map(hex, adjacent)))
        if args.negative:
            subject.negatives()


if __name__ == "__main__":
    main()
