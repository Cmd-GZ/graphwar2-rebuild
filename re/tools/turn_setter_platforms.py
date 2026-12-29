#!/usr/bin/env python3
"""Exercise the 2.0.60 Windows and Android EndOfTurnInfo receivers and setters.

Execute the real add_event into a preallocated empty deque. Only the weak
module lookup is simulated on the typed inbound path. Direct non-boolean
flags and --negative word substitutions are machine-level source checks,
not events a player is known to be able to generate. The optional player
arguments require release builds with named functions. They also check
the two callers of the common deadline getter and the return guard.
"""

import argparse
from hashlib import sha256
from itertools import product
from pathlib import Path
import struct
import subprocess

from linux_oracle import _require as check
from module_container_oracle import AndroidOracle
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
from unicorn import arm64_const as arm
from unicorn import x86_const as x86
from player_machine import player_elf_machines, rustc_196
from turn_deadline_sites import KEYS, call_target, direct, instructions, read_sites, setup
from turn_membership import Arm
from windows_machine import WindowsMachine
from windows_pe_check import ORIGINAL_SHA256, load_dll

WORD = (1 << 32) - 1
EXCLUSIVE = (1 << 64) - 1
TAG = (1 << 63) + 49
TURN = ("graphwar_turn_manager", "GraphwarTurnManager")
REMOTE = ("graphwar_remote_event_handler", "GraphwarRemoteEventHandler")
QUEUE = ("graphwar_event_queue", "GraphwarEventQueue")


def info(tick, mode):
    return struct.pack("<QIB", TAG, tick, mode)


def fields(flag, tick):
    return struct.pack("<II", flag, tick)


class Subject:
    def __init__(self, android):
        self.low_bit = android
        if android:
            m = self.m = AndroidOracle()
            nm = subprocess.check_output(["nm", "-S", "-C", "--defined-only", m.so], text=True)
            self.setter, self.remote, self.add = 0x49A708, 0x3E6DF0, 0x3D7A40
            for pc, owner, name in (
                (self.setter, TURN, "set_end_of_turn_tick"),
                (self.remote, REMOTE, "handle_server_remote_event"),
                (self.add, QUEUE, "add_event"),
            ):
                end = "::".join(("graphwarrust", *owner, name))
                hits = [int(row.split()[0], 16) for row in nm.splitlines() if row.endswith(end)]
                check(hits == [pc], (end, hits))
            self.ip = arm.UC_ARM64_REG_PC
            self.reg = (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2)
            self.lock_pc = 0x49A77C
            self.read_flag, self.read_tick = 0x49A780, 0x49A788
            m.uc.hook_add(UC_HOOK_CODE, self.arm_lookup, begin=0x4A2FBC, end=0x4A2FBC)
        else:
            m = self.m = WindowsMachine()
            self.setter = m.method(TURN, "set_end_of_turn_tick", 0x4AD70)
            self.remote = m.method(REMOTE, "handle_server_remote_event", 0x19B180)
            self.add = m.method(QUEUE, "add_event", 0x18C9C0)
            self.ip, self.reg = x86.UC_X86_REG_RIP, m.ARGS[:3]
            self.lock_pc = 0x18004ADE5
            self.read_flag, self.read_tick = 0x18004ADF3, 0x18004ADF9
            m.hook(0x180052AA0, self.lookup)

        self.allocate()

    def allocate(self):
        m = self.m
        self.turn, self.arc, self.queue = (m.alloc(n) for n in (56, 144, 88))
        for obj in (self.turn, self.arc, self.queue):
            m.wr(obj, struct.pack("<3Q", 8, 1, 0))
        self.weak, self.incoming, self.slot = m.alloc(8), m.alloc(72), m.alloc(72)
        m.wq(self.turn + 32, self.queue)
        m.wq(self.turn + 48, self.arc)
        m.wr(self.queue + 24, struct.pack("<7Q", 1, self.slot, 0, 0, 0, 8, 0))
        m.uc.hook_add(UC_HOOK_CODE, self.entry, begin=self.setter, end=self.setter)
        m.uc.hook_add(UC_HOOK_CODE, self.publish, begin=self.add, end=self.add)
        m.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.queue_write, begin=self.queue + 16, end=self.queue + 23
        )
        m.uc.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.timer, begin=self.arc + 56, end=self.arc + 63
        )

    def lookup(self, arg, *_):
        check(arg == self.weak and self.m.rq(self.turn) == 8, "weak lookup")
        self.m.wq(self.turn, 9)
        self.trace.append("lookup")
        return self.turn

    def arm_lookup(self, u, *_):
        u.reg_write(self.reg[0], self.lookup(u.reg_read(self.reg[0])))
        u.reg_write(self.ip, u.reg_read(arm.UC_ARM64_REG_X30))

    def entry(self, u, *_):
        check(u.reg_read(self.reg[0]) == self.turn + 24, "setter receiver")
        check(self.m.rq(self.turn + 16) == EXCLUSIVE, "turn not borrowed")
        self.trace.append(("enter", *(u.reg_read(reg) & WORD for reg in self.reg[1:])))

    def publish(self, u, *_):
        check(u.reg_read(self.reg[0]) == self.queue + 24, "queue receiver")
        check(self.m.rq(self.arc + 16) == 1 and self.m.rq(self.queue + 16) == EXCLUSIVE, "locks")
        self.trace.append(("add", self.m.rd(u.reg_read(self.reg[1]), 13)))

    def queue_write(self, u, kind, p, size, value, _):
        check((p, size) == (self.queue + 16, 8) and self.m.rq(self.arc + 16) == 1, "queue write")
        self.trace.append(("queue", value & EXCLUSIVE))
        if value & EXCLUSIVE == EXCLUSIVE:
            check(u.reg_read(self.ip) == self.lock_pc, "unexpected queue borrow site")
            check(self.m.rd(self.arc + 56, 8) == fields(*self.args), "pre-borrow fields")
            if self.replace:
                self.m.wr(self.arc + 56, fields(*self.replace))

    def timer(self, u, kind, p, size, value, _):
        check(self.m.rq(self.arc + 16) == 1, "turn mutex")
        if kind == UC_MEM_WRITE:
            check(self.m.rq(self.queue + 16) == 0, "write after queue borrow")
            self.trace.append(("write", p - self.arc, size, value & WORD))
        else:
            check(self.m.rq(self.queue + 16) == EXCLUSIVE, "read outside queue borrow")
            self.trace.append(("read", u.reg_read(self.ip), p - self.arc, size))

    def run(self, flag, tick, *, mode=None, replace=None):
        m = self.m
        self.trace = []
        self.args, self.replace = (flag, tick), replace
        m.wq(self.queue + 48, 0)
        m.wr(self.slot, b"\xcc" * 72)
        m.wr(self.arc + 56, fields(flag ^ WORD, tick ^ WORD))
        expected = []
        if mode is not None:
            m.wr(self.incoming, info(tick, mode))
            m.invoke(self.remote, self.incoming, 0, self.weak)
            expected.append("lookup")
        else:
            m.wq(self.turn + 16, EXCLUSIVE)
            m.invoke(self.setter, self.turn + 24, flag, tick)
            check(m.rq(self.turn + 16) == EXCLUSIVE, "caller borrow")
            m.wq(self.turn + 16, 0)
        current = replace or self.args
        active = current[0] & (1 if self.low_bit else 255)
        result = info(current[1] if active else 0, 1 if flag & 1 else 5)
        expected.extend(
            [
                ("enter", flag, tick),
                ("write", 56, 4, flag),
                ("write", 60, 4, tick),
                ("queue", EXCLUSIVE),
                ("read", self.read_flag, 56, 4 if self.low_bit else 1),
            ]
        )
        if active:
            expected.append(("read", self.read_tick, 60, 4))
        expected.extend([("add", result), ("queue", 0)])
        check(self.trace == expected, (self.args, replace, self.trace, expected))
        for obj in (self.turn, self.arc, self.queue):
            check(m.rd(obj, 24) == struct.pack("<3Q", 8, 1, 0), "retained borrow or handle")
        check(m.rd(self.arc + 56, 8) == fields(*current), "stored fields")
        check(m.rq(self.queue + 48) == 1 and m.rd(self.slot, 13) == result, "queued event")
        if replace:
            stale = info(tick if flag else 0, 1 if flag else 5)
            check(result != stale, "weak control")
            print("substitute", self.args, current, "=>", struct.unpack("<IB", result[8:]))
        return result


def exercise(vm, negative):
    ticks = (0, 1, WORD)
    flags = (0, 1, 2, 3, 255, 256, WORD)
    received = [vm.run(int(mode != 5), tick, mode=mode) for tick, mode in product(ticks, range(6))]
    direct = {(f, t): vm.run(f, t) for f, t in product(flags, ticks)}
    print(
        hex(vm.setter),
        len(received),
        "remote,",
        len(direct),
        "direct; reads",
        hex(vm.read_flag),
        hex(vm.read_tick),
    )
    substitutions = {}
    if negative:
        for before, after in ((1, 0), (0, 1), (1, 2), (1, 256), (1, 1)):
            substitutions[before, after] = vm.run(before, 100, replace=(after, 200))
    check(
        len(received) == 18 and len(direct) == 21 and len(substitutions) == (5 if negative else 0),
        "incomplete setter coverage",
    )
    return received, direct, substitutions


class Rebuilt(Subject):
    """Resolve the player symbols and verify the borrow and publication sites."""

    def __init__(self, m, symbol, android, typed=False):
        self.m = m
        self.low_bit = android and typed
        lookup = symbol(
            "::GraphwarModuleContainer>::get_module_wk::<gw2_rebuild::graphwar_turn_manager::GraphwarTurnManager>"
        )[0]
        self.remote = symbol("::GraphwarRemoteEventHandler>::handle_server_remote_event")[0]
        self.add = symbol("::GraphwarEventQueue>::add_event")[0]
        setter = symbol("::GraphwarTurnManager>::set_end_of_turn_tick")
        self.setter = setter[0]
        ops = instructions(m, android, setter)
        [publish] = [op.address for op in ops if call_target(m, op, android) == self.add]
        if android:
            self.ip = arm.UC_ARM64_REG_PC
            self.reg = (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2)
            m.uc.hook_add(UC_HOOK_CODE, self.arm_lookup, begin=lookup, end=lookup)
            [self.lock_pc] = [
                op.address
                for op in ops
                if op.address < publish
                and op.mnemonic == "str"
                and op.op_str.startswith("x")
                and op.op_str.endswith(", #0x10]")
            ]
            [self.read_flag] = [
                op.address
                for op in ops
                if op.mnemonic == ("ldr" if typed else "ldrb")
                and op.op_str.startswith("w")
                and op.op_str.endswith(", #0x38]")
            ]
            if typed:
                [read] = [op for op in ops if op.address == self.read_flag]
                [guard] = [op for op in ops if op.address == self.read_flag + 4]
                check(
                    guard.mnemonic == "tbz"
                    and guard.op_str.startswith(read.op_str.split(",")[0] + ", #0,"),
                    "typed deadline must test bit zero",
                )
            [self.read_tick] = [
                op.address
                for op in ops
                if op.mnemonic == "ldr"
                and op.op_str.startswith("w")
                and op.op_str.endswith(", #0x3c]")
            ]
        else:
            self.ip, self.reg = x86.UC_X86_REG_RIP, m.ARGS[:3]
            m.hook(lookup, self.lookup)
            [self.lock_pc] = [
                op.address
                for op in ops
                if op.mnemonic == "mov"
                and op.op_str.startswith("qword ptr [")
                and op.op_str.endswith(" + 0x10], 0xffffffffffffffff")
            ]
            [self.read_flag] = [
                op.address
                for op in ops
                if op.mnemonic == "cmp"
                and op.op_str.startswith("byte ptr [")
                and op.op_str.endswith(" + 0x38], 0")
            ]
            [self.read_tick] = [
                op.address
                for op in ops
                if op.mnemonic == "mov"
                and ", dword ptr [" in op.op_str
                and op.op_str.endswith(" + 0x3c]")
            ]
        check(self.lock_pc < self.read_flag < self.read_tick < publish, "publication order")
        self.allocate()
        m.uc.ctl_flush_tb()


def player(path, android, negative, typed=False):
    if android:
        check(player_elf_machines([path]) == {path: 183}, "expected Android AArch64 player")
        m = Arm(path)
        data = m.data
        flags = "-SC"
    else:

        class WindowsPlayer(WindowsMachine):
            def specimen(self):
                pe = load_dll(path, expect_sha=False)
                check(pe.sha256 != ORIGINAL_SHA256, "reference passed as Windows player")
                return pe

        m = WindowsPlayer()
        data = m.pe.data
        flags = "-C"

    lines = subprocess.check_output(["nm", flags, "--defined-only", path], text=True).splitlines()
    check(data == path.read_bytes(), "player changed during inspection")
    print(path.name, sha256(data).hexdigest())

    # Resolve old generic lookups by the inbound branch that calls this setter.
    # Legacy names omit the type argument, including the desired turn module.
    legacy = android and rustc_196(path) and any(
        line.endswith("::GraphwarTurnManager::set_end_of_turn_tick") for line in lines
    )

    def symbol(end):
        lookup = end.startswith("::GraphwarModuleContainer>::get_module_wk::")
        if legacy and lookup:
            handler = symbol("::GraphwarRemoteEventHandler>::handle_server_remote_event")
            setter = symbol("::GraphwarTurnManager>::set_end_of_turn_tick")[0]
            ops = instructions(m, True, handler)
            [index] = [i for i, op in enumerate(ops) if call_target(m, op, True) == setter]
            before = [op for op in ops[:index] if op.mnemonic in ("bl", "blr")]
            caller = before[-1]
            callee = call_target(m, caller, True)
            check(callee and caller.address + 44 == ops[index].address, "turn lookup call")
            key = "gw2_rebuild::graphwar_module_container::GraphwarModuleContainer::get_module_wk"
            matches = [
                row for line in lines
                if (row := line.split(None, 3))[-1] == key and int(row[0], 16) == callee
            ]
        elif legacy:
            from history_recording_pair import arm_owner

            owner, method = end.removeprefix("::").split(">::")
            key = arm_owner(owner) + "::" + method
            matches = [line.split() for line in lines if line.split(None, 3)[-1] == key]
        else:
            matches = [line.split() for line in lines if line.endswith(end)]
        check(len(matches) == 1, ("missing or ambiguous player method", end, len(matches)))
        [row] = matches
        start = int(row[0], 16)
        if android:
            size = int(row[1], 16)
        else:
            check(row[1] in ("T", "t") and start in m.text, ("missing COFF", end))
            size = min(pc for pc in m.text if pc > start) - start
        check(size > 0, end)
        return start, size

    # Older Windows players also export get_end_of_turn_tick as a projection.
    # Both direct caller edges and all raw return words must select the reader.
    old = "::GraphwarTurnManager>::deadline_words"
    name = old if any(row.endswith(old) for row in lines) else "::GraphwarTurnManager>::get_end_of_turn_tick"
    deadline = symbol(name)
    print("shared getter", name.rsplit("::", 1)[-1], hex(deadline[0]))
    sites = [deadline]
    sites.extend(symbol(f"::{owner}>::{name}") for _, owner, name in KEYS[1:])
    # Finish the separate setup-queue experiment before attaching setter hooks.
    for test in (read_sites, direct, setup):
        test(path.name, m, android, sites, False)
    return exercise(Rebuilt(m, symbol, android, typed), negative)


def compare(reference, other, mismatches, negative):
    rr, rd, rs = reference
    pr, pd, ps = other
    check(rr == pr, "18 inbound headers")
    check(rd.keys() == pd.keys() and rs.keys() == ps.keys(), "coverage")
    diff = [key for key in rd if rd[key] != pd[key]]
    subs = [key for key in rs if rs[key] != ps[key]]
    check(diff == ([(2, 1), (2, WORD)] if mismatches else []), ("direct", diff))
    check(subs == ([(1, 2)] if mismatches and negative else []), ("substitutions", subs))
    print("18 inbound headers matched, direct differences", diff, "substitution differences", subs)


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--negative", action="store_true")
    p.add_argument("--windows-player", type=Path)
    p.add_argument("--android-player", type=Path)
    p.add_argument(
        "--typed-android", action="store_true",
        help="require a word read followed by a bit-zero test in the Android player",
    )
    args = p.parse_args()
    if args.typed_android and args.android_player is None:
        p.error("--typed-android requires --android-player")
    if not __debug__:
        p.error("run without -O")
    win = exercise(Subject(False), args.negative)
    arm64 = exercise(Subject(True), args.negative)
    compare(win, arm64, True, args.negative)
    for android, path, baseline in [
        (False, args.windows_player, win),
        (True, args.android_player, arm64),
    ]:
        if path:
            compare(
                baseline,
                player(path.resolve(strict=True), android, args.negative, args.typed_android and android),
                android and not args.typed_android,
                args.negative,
            )
        else:
            print("SKIP player", "Android" if android else "Windows")


if __name__ == "__main__":
    main()
