#!/usr/bin/env python3
"""Inspect checkpoint lookup, including the final comparison on an exact hit.

Run the previous and next commands and the terminal
clip lookup on local release images. Stub manager lookup, Instant::now and
inject_events, leaving selection, pause checks and caller refcounts intact.
The current rebuilt libraries fold the clip search into on_video_target.
"""

import argparse
from bisect import bisect_right
from pathlib import Path
import struct
import subprocess

from capstone import Cs, CS_ARCH_X86, CS_MODE_64, CS_ARCH_ARM64, CS_MODE_ARM
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_CODE
from unicorn import arm64_const as arm, x86_const as x86

from crossarch_emu import A64
from module_container_oracle import AndroidOracle
from player_machine import Machine, player_elf_machines, rustc_196
from screenshot_lifetime import player_shift
from replay_empty_scope import Replay, guests, MASK, METHODS

NEXT, PREV = "go_to_next_checkpoint", "go_to_previous_checkpoint"
MAX = 2**32 - 1
TEST = (2, 4, 9, 16, 99)
TABLES = ((), (0,), (2,), (MAX,), TEST, (0, 1, 2, 2, 2, 4, MAX), (1, 2, 2, 3), (0, MAX))


class BranchMismatch(AssertionError):
    """The measured final comparison does not use the requested branch form."""


class ArmPlayer(A64):
    invoke = AndroidOracle.invoke


def rebuilt(path):
    with path.open("rb") as src:
        header = src.read(20)
    assert header.startswith(b"\x7fELF\x02\x01\x01")
    assert header[16:20] in (b"\x03\0\xb7\0", b"\x03\0\x3e\0")
    a64 = header[18:20] == b"\xb7\0"
    if a64:
        m = ArmPlayer(str(path))
        names = [
            (int(a, 16), n)
            for a, _, n in (
                row.split(None, 2)
                for row in subprocess.check_output(
                    ["nm", "-C", "--defined-only", path], text=True
                ).splitlines()
            )
        ]
        m.symbols = names
    else:
        m = Machine(path)
        names = m.symbols

    def one(text):
        (p,) = {pc for pc, n in names if n.endswith(text)}
        return p

    t = one("::get_module::<gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler>")
    s = one("::get_module::<gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager>")
    now = one("<std::time::Instant>::now")
    pcs = [
        one("::GraphwarReplayPlayer>::" + name) if name in (NEXT, PREV, "inject_events") else None
        for name in METHODS
    ]
    return f"player/{path.parent.name}", m, a64, (t, s, now, *pcs)


def clip_entry(platform, m):
    if platform == "Linux":
        return 0x515140
    if platform == "Android":
        return 0x40745C
    if platform == "Windows":
        return m.method(
            ("graphwar_backend", "GraphwarBackend"), "get_next_clip_checkpoint", 0x12F190
        )
    if platform.startswith("macOS"):
        return m.image.one(
            "<graphwarrust::graphwar_backend::GraphwarBackend>::get_next_clip_checkpoint"
        )
    return None


class Seek(Replay):
    def __init__(self, guest, path=None):
        super().__init__(*guest)
        if path is not None:
            self.unset = 10**9 if rustc_196(path) else MAX
        self.table = self.vm.alloc(128)
        self.arch = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if self.arm else Cs(CS_ARCH_X86, CS_MODE_64)
        self.vm.uc.hook_add(UC_HOOK_MEM_READ, self.read, begin=self.table, end=self.table + 127)
        self.query = clip_entry(self.platform, self.vm) if path is None else None
        self.inline = False
        if path is not None:
            scopes = {
                pc for pc, n in self.vm.symbols if n.endswith("::CommandBusHost>::on_video_target")
            }
            direct = {
                pc
                for pc, n in self.vm.symbols
                if n.endswith("::GraphwarBackend>::get_next_clip_checkpoint")
            }
            if direct:
                (self.query,) = direct
            elif scopes:
                (self.query,) = scopes
                self.inline = True
                shift = (
                    0
                    if self.arm
                    else player_shift(
                        self.vm, self.vm.pick("::GraphwarRootNode>::request_permissions_result")
                    )
                )
                self.root = self.vm.alloc(0x1800)
                self.dest = self.root + 0x1FC + shift
                self.backend = self.vm.alloc(24 + 608)
                self.vm.wr(self.root, bytes(0x1800))
                self.vm.wr(self.root + 0x168 + shift, struct.pack("<Q", self.backend))
                if shift:
                    self.vm.wr(self.root + 0xC8, struct.pack("<Q", MASK))
                self.vm.wr(self.backend, struct.pack("<3Q", 1, 1, 0) + bytes(608))
                self.vm.wr(self.backend + 0x1F8, struct.pack("<Q", 1))
                self.vm.wr(self.backend + 0x238, struct.pack("<Q", self.modules))

    def read(self, uc, mode, addr, size, value, _):
        assert size == 4 and not (addr - self.table) % 4
        self.read_pcs.append(uc.reg_read(arm.UC_ARM64_REG_PC if self.arm else x86.UC_X86_REG_RIP))
        self.reads.append((addr - self.table) // 4)

    def interval(self, uc, *_):
        p, start, end, c = (uc.reg_read(reg) for reg in self.regs)
        m = self.vm
        assert (p, c) == (self.player, self.client)
        assert m.rq(self.tick + 16) == m.rq(self.modules + 16) == 0
        self.interval_call = start, end & MAX, m.rq(self.tick + 88) & MAX, m.rq(self.tick)
        self.log += "I"
        if self.arm:
            uc.reg_write(arm.UC_ARM64_REG_PC, uc.reg_read(arm.UC_ARM64_REG_LR))
        else:
            sp = uc.reg_read(x86.UC_X86_REG_RSP)
            uc.reg_write(x86.UC_X86_REG_RSP, sp + 8)
            uc.reg_write(x86.UC_X86_REG_RIP, m.rq(sp))

    def data(self, values, key, paused, cursor):
        m = self.vm
        for a in (self.tick, self.state, self.modules):
            m.wr(a, struct.pack("<3Q", 1, 1, 0))
        m.wr(self.client, struct.pack("<64xQ", self.modules))
        m.wr(
            self.tick + 24,
            struct.pack("<QI4xQI4xQI20xI", 0, 0, 0, 30000000, 50, 0 if paused else self.unset, key),
        )
        n = len(values)
        m.wr(self.table, struct.pack(f"<{n}I", *values) + bytes(128 - 4 * n))
        self.obj = struct.pack(
            "<12Q", int(cursor is not None), cursor or 0, 0, 8, 0, n, self.table, n, 0, 4, 0, key
        )
        m.wr(self.player, self.obj)
        self.reads, self.read_pcs, self.log, self.interval_call = [], [], "", None

    def step(self, name, values, key, paused, cursor):
        self.data(values, key, paused, cursor)
        m = self.vm
        m.invoke(self.entry[name], self.player, self.client)
        pos = bisect_right(values, key)
        expected = None
        if name == NEXT:
            if pos < len(values):
                expected = 0 if cursor is None else (cursor + 1) & MASK, values[pos], key, 1
            log = ("I" if expected else "") + "T"
        else:
            if values:
                index = max(0, pos - 1 - int(pos > 0 and values[pos - 1] == key))
                expected = (0, values[index], values[0], 2)
            log = "T" + ("I" if expected else "")
        assert self.interval_call == expected, (
            self.platform,
            name,
            values,
            key,
            cursor,
            self.interval_call,
            expected,
        )
        assert m.rq(self.tick + 88) & MAX == (values[0] if name == PREV and values else key)
        assert self.log == log + ("t" if paused else "Nt"), (self.platform, name, self.log)
        assert m.rd(self.tick + 56, 12) == struct.pack(
            "<QI", *((50, 0) if paused else (100, 200000001))
        )
        assert m.rd(self.player, 96) == self.obj
        for a in (self.tick, self.modules):
            assert m.rq(a) == 1 and m.rq(a + 16) == 0
        assert all(0 <= i < len(values) for i in self.reads)
        return tuple(self.reads)

    def clips(self, values, key, tag):
        self.data(values, key, False, None)
        m = self.vm
        p = self.backend + 24 if self.inline else self.player
        n = len(values)
        m.wr(
            p,
            struct.pack("<Q", tag)
            + self.obj[8:40]
            + struct.pack("<6Q", 0, 4, 0, n, self.table, n)
            + self.obj[88:],
        )
        expected = next((v for v in values if v > key), None) if tag != 2 else None
        if self.inline:
            m.wr(self.dest, struct.pack("<I", 77))
            m.invoke(self.query, self.root, 0)
            assert m.rq(self.backend + 16) == 0
            assert self.log == "Tt" and m.rq(self.tick) == 1
            assert m.rq(self.dest) & MAX == (77 if expected is None else expected)
        else:
            m.invoke(self.query, p, key)
            present = m.uc.reg_read(arm.UC_ARM64_REG_X0 if self.arm else x86.UC_X86_REG_RAX) & MAX
            value = m.uc.reg_read(arm.UC_ARM64_REG_X1 if self.arm else x86.UC_X86_REG_RDX) & MAX
            assert present == int(expected is not None), (
                self.platform,
                values,
                key,
                expected,
                present,
            )
            if present:
                assert value == expected
        if tag == 2:
            assert self.reads == []
        else:
            assert all(0 <= i < n for i in self.reads)
        return tuple(self.reads)

    def compare(self, mode, binary):
        # Exact key and gap choose the same tick. A distinct final branch is
        # observable on the original before any effects of the chosen index.
        pc = self.entry[mode] if mode != "clip" else self.query
        traces = []
        for key in (4, 5):
            pcs = []
            # Inline clip lookups may have a branch target outside the
            # initial block. Keep the taken edge as well as the table reads.
            h = self.vm.uc.hook_add(UC_HOOK_CODE, lambda u, a, *_: pcs.append(a))
            # A reinstalled instruction hook must also see previously translated blocks.
            self.vm.uc.ctl_flush_tb()
            if mode == "clip":
                offsets = self.clips(TEST, key, 0)
            else:
                offsets = self.step(mode, TEST, key, False, None)
            self.vm.uc.hook_del(h)
            assert pcs and pcs[0] == pc, (mode, self.platform)
            traces.append((pcs, offsets, self.read_pcs))
        a, b = traces
        if mode != PREV:
            assert a[1] == b[1] == (2, 1, 2, 1, 2) and a[2][-2] == b[2][-2], (a, b)
        else:
            assert (a[1], b[1]) == ((2, 1, 2, 1, 0, 0), (2, 1, 2, 1, 1, 0))
        split = next((i for i, (x, y) in enumerate(zip(a[0], b[0])) if x != y), None)
        print(
            mode,
            hex(pc),
            a[1],
            b[1],
            "same path"
            if split is None
            else " ".join(hex(i) for i in (a[0][split - 1], a[0][split], b[0][split])),
        )
        if split is None:
            assert a[0] == b[0], (self.platform, mode, len(a[0]), len(b[0]))
        elif mode != PREV:
            hit, miss = a[0][split], b[0][split]
            origin = a[0][split - 1]
            ins = next(self.arch.disasm(self.vm.rd(origin, 16), origin))
            equal = ins.mnemonic in ("je", "b.eq")
            assert equal or ins.mnemonic in ("jne", "b.ne"), ins
            branch = int(ins.op_str.lstrip("#"), 0)
            assert ((hit, miss) if equal else (miss, hit)) == (branch, origin + ins.size)
            # The terminal comparison immediately precedes the branch on Linux
            # and Android. Other releases can interpose a flag-preserving move.
            assert a[0].index(a[2][-2]) < split < a[0].index(a[2][-1])
        if binary is not None and bool(split) != binary:
            raise BranchMismatch(self.platform, mode, binary, split)

    def cases(self, binary):
        result = []
        assert self.query is not None, "missing clip query"
        for mode in (NEXT, PREV, "clip"):
            self.compare(mode, binary if mode != PREV else None)
        player = None
        if self.platform == "Windows":
            player = self.vm.method(
                ("graphwar_replay_player", "GraphwarReplayPlayer"),
                "get_next_clip_checkpoint",
                0x18E8A0,
            )
            self.query, player = player, self.query
            self.compare("clip", True)
            self.query, player = player, self.query
        query_count = 0
        for v in TABLES:
            for key in (0, 1, 2, 3, 4, 5, 10, MAX - 1, MAX):
                for name in (NEXT, PREV):
                    for paused, cursor in ((False, None), (True, 6), (False, MASK)):
                        result.append(self.step(name, v, key, paused, cursor))
                for tag in (0, 1, 2):
                    calls = self.clips(v, key, tag)
                    query_count += 1
                    if tag != 2:
                        assert calls == result[-6], (self.platform, v, key, tag, calls, result[-6])
                        if player:
                            self.query, player = player, self.query
                            assert self.clips(v, key, tag) == calls
                            query_count += 1
                            self.query, player = player, self.query
        assert len(result) == 432 and query_count == (360 if player else 216)
        print(len(result), "ordinary seeks,", query_count, "clip queries")
        return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", action="append", type=Path, default=[])
    p.add_argument("--previous", action="append", type=Path, default=[])
    p.add_argument("--negative", action="store_true", help="reject a reversed final-branch expectation")
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    player_elf_machines(args.player, args.previous)
    reference = None
    count = 0
    for guest in guests():
        count += 1
        rows = Seek(guest).cases(True)
        if reference is None:
            reference = rows
        assert reference == rows
    assert count == 5
    for path, binary in [(path, False) for path in args.previous] + [
        (path, True) for path in args.player
    ]:
        sample = Seek(rebuilt(path), path)
        assert sample.cases(binary) == reference
        if args.negative:
            for mode in (NEXT, "clip"):
                try:
                    sample.compare(mode, not binary)
                except BranchMismatch as error:
                    platform, label, expected, split = error.args
                    assert (platform, label, expected) == (sample.platform, mode, not binary)
                    assert bool(split) == binary
                    print("Rejected reversed comparison", platform, label)
                else:
                    raise AssertionError(("accepted reversed comparison", path, mode))
    if not args.player:
        print("SKIP updated player: no library specified")
    if args.negative and not (args.player or args.previous):
        print("SKIP reversed comparison: no player library specified")
