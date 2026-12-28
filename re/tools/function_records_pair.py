#!/usr/bin/env python3
"""Compare Linux FunctionInfo replacement, including the two event clones.

The initial tick, empty registry and empty queue are synthetic. Execute the
registry insert and lookup, cyclic manager constructor, parser, table writes,
old record drops and event insertion in both images. Stop at failure entry
without simulating panic unwinding. Use symbolized release player libraries.
"""

import argparse
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from linux_oracle import REF_DIR, LinuxOracle, _require as check
from campaign_dispatch import calls
from history_recording_pair import LinuxRoom, REGISTRY, arm_targets
from legacy_manager_sites import legacy_manager
from player_machine import Machine, AX, DI, SI, DX, SP, IP, rustc_196


ORIGINAL = REF_DIR / "game/libgraphwarrust.so"
PREVIOUS = "9f0f970b44fc7a26f2a4184c1b02b8613144767b2faf398d2bbebb4be5e36253"
HIGH = 1 << 63
MUT = 2**64 - 1
SID = 210
CORRECTION = b"sin(x)-0.875"
CASES = {
    # raw, correction, buffer, initial shared queue borrow, failed event allocation
    "replace": (b"sinx", CORRECTION, False, 0, 0),
    "buffered": (b"same", b"x+12", True, 0, 0),
    "empty-raw": (b"", CORRECTION, False, 0, 0),
    "empty-correction": (b"x", b"", False, 0, 0),
    "reset": (b"", None, False, 0, 0),
    "raw-only": (b"x", None, False, 0, 0),
    "busy": (b"sinx", CORRECTION, False, 1, 0),
    "busy-raw-only": (b"x", None, False, 1, 0),
    "fail-first": (b"sinx", CORRECTION, False, 0, 1),
    "fail-second": (b"sinx", CORRECTION, False, 0, 2),
}


def words(*args):
    return pack("<" + "Q" * len(args), *args)


class Stop(Exception):
    pass


def legacy_entries(path):
    """Bind generic calls to typed registry entries in a real client."""
    room = LinuxRoom(path)
    adds = set(room.sites(REGISTRY + "::add_module"))
    ctors = set(room.sites("alloc::rc::Rc<T,A>::new_cyclic_in"))
    arguments, results = [], []

    def before(u, _, size, target):
        arguments.append((target, u.reg_read(DI), u.reg_read(SI)))

    def after(u, _, size, target):
        results.append((target, u.reg_read(AX)))

    for begin, end, target in calls(room, room.constructor):
        if target in adds or target in ctors:
            room.uc.hook_add(UC_HOOK_CODE, before, target, begin=begin, end=begin)
        if target in ctors:
            room.uc.hook_add(UC_HOOK_CODE, after, target, begin=end, end=end)
    room.open_client()
    modules = room.rq(room.modules)
    types = room.legacy_module_types()
    registrations = [(pc, slot, rc) for pc, slot, rc in arguments if pc in adds]
    check(len(registrations) == 22)
    check({(slot, rc) for _, slot, rc in registrations} == {(modules + 24, rc) for rc in types})
    [add] = [pc for pc, _, rc in registrations if types[rc] == "GraphwarTickHandler"]
    [new] = [pc for pc, rc in results if types.get(rc) == "GraphwarFunctionManager"]
    check([(q, m) for pc, q, m in arguments if pc == new] == [(room.queue, modules)])
    return {"new": new, "add": add}


class Records(Machine):
    def __init__(self, player):
        self.reference = ref = player is None
        super().__init__(player or ORIGINAL, reference=ref)
        self.absent = HIGH if ref or rustc_196(player) else MUT
        legacy = not ref and legacy_manager(
            self, "graphwar_game_client::GraphwarGameClient"
        )
        self.pc = legacy_entries(player) if legacy else {}

        def entry(key, orig, suffix):
            if key in self.pc:
                return
            if legacy and suffix.startswith("::Graphwar"):
                [self.pc[key]] = arm_targets(self.symbols, suffix)
            else:
                self.pc[key] = orig if ref else self.pick(suffix)

        entry(
            "new",
            0x5236E0,
            (
                "::GraphwarFunctionManager>::new",
                "::new_cyclic_in::<<gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager>::new::{closure#0}>",
            ),
        )
        entry(
            "add",
            0x469810,
            "::add_module::<gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler>",
        )
        entry("set", 0x455E30, "::GraphwarFunctionManager>::set_function")
        entry("points", 0x456810, "::GraphwarFunctionManager>::set_function_points")
        entry(
            "active", 0x456B80, "::GraphwarFunctionManager>::set_function_active_tick"
        )
        entry("publish", 0x3D3530, "::GraphwarEventQueue>::add_event")
        entry("busy", 0x9252F0, "core::cell::panic_already_borrowed")
        entry("oom", 0x91DD8C, "alloc::raw_vec::handle_error")
        if ref:
            for slot, label in [
                (0x9BAC80, "publish"),
                (0x9BA6D0, "busy"),
                (0x9BA620, "oom"),
            ]:
                check(self.rq(slot) == self.pc[label], label)
        self.observing = False
        for key in ("publish", "busy", "oom"):
            pc = self.pc[key]
            self.uc.hook_add(UC_HOOK_CODE, self.capture, key, begin=pc, end=pc)
        for name in ("alloc", "dealloc"):
            pc = self.one("__rustc::__rust_" + name)
            old = self.hooks[pc]
            self.hooks[pc] = lambda u, n=name, fn=old: self.heap_op(u, n, fn)

    def prepare(self):
        self.queue = q = self.alloc(88)
        self.wr(q, words(1, 1, 0, 0, 8, 0, 0, 0, 8, 0, 0))
        modules, ctrl = self.alloc(72), self.alloc(16)
        self.wr(ctrl, b"\xff" * 16)
        self.wr(modules, words(1, 2, 0, ctrl, 0, 0, 0, 123, 456))
        self.tick = t = self.alloc(96)
        self.wr(t, words(1, 1, 0))
        self.invoke(self.pc["add"], modules + 24, t)
        check(self.rq(t) == 1 and self.rq(modules + 48) == 1)
        self.fm = self.invoke(self.pc["new"], q, modules) + 24
        check(self.rd(self.fm, 24) == words(self.fm - 24, q, modules))
        self.table = self.rq(self.fm + 24) + 24
        check(self.rq(self.table + 24) == 0)
        self.set(b"x", b"x+0.75", 101)
        vec, ptr = self.alloc(24), self.new(48, 8)
        self.wr(ptr, pack("<6d", -1.0, 2.0, 0.0, 0.0, 1.0, -2.0))
        self.wr(vec, words(3, ptr, 3))
        self.invoke(self.pc["points"], self.fm, SID, vec)
        self.invoke(self.pc["active"], self.fm, SID, 1, 115)
        p = self.row()
        check(self.rd(p + 72, 24) == words(3, ptr, 3))
        check(self.rd(p + 96, 16) == pack("<4I", 1, 101, 1, 115))
        self.old = {
            self.rq(p + i * 24 + 8): label
            for i, label in enumerate(("tokens", "raw", "correction", "points"))
        }
        check(len(self.old) == 4 and self.old.keys() <= self.blocks.keys())
        check(self.rq(q + 48) == 3 and self.rq(q + 72) == 0)
        base = self.rq(q + 32)
        check([self.rq(base + i * 72) - HIGH for i in range(3)] == [35, 37, 36])
        check(self.strings(base + 8) == (b"x", b"x+0.75"))

    def row(self):
        [a] = LinuxOracle.buckets(self, self.table, 120)
        check(self.u32(a) == SID and self.rq(self.table + 24) == 1)
        return a + 8

    def strings(self, a):
        def value(p):
            cap, data, n = unpack("<3Q", self.rd(p, 24))
            if cap == self.absent:
                return None
            check(n <= cap < 512 and (not n or self.blocks[data] == (cap, 1)))
            return self.rd(data, n) if n else b""

        return value(a), value(a + 24)

    def mark(self, name, site):
        borrow = self.rq(self.queue + 16)
        check(self.u32(self.table - 8) == 1 and self.rq(self.tick) == 2)
        check(self.rq(self.tick + 16) == 0 and borrow in (0, 1, MUT))
        self.events.append((name, -1 if borrow == MUT else borrow))
        self.sites.append(hex(site))

    def heap_op(self, u, name, fn):
        if self.observing:
            arg = u.reg_read(DI)
            site = self.rq(u.reg_read(SP))
            if name == "dealloc" and arg in self.old:
                self.mark("drop-" + self.old[arg], site)
            elif name == "alloc" and self.u32(self.table - 8) and u.reg_read(SI) == 1:
                self.attempts += 1
                self.mark("alloc-" + str(arg), site)
                if self.attempts == self.fail:
                    self.failed_size = arg
                    return 0
        return fn(u)

    def host(self, u, name):
        if name in ("__cxa_thread_atexit_impl", "pthread_atfork", "__register_atfork"):
            return 0
        if name == "syscall" and u.reg_read(DI) == 318:
            n = u.reg_read(DX)
            check(n <= 256)
            self.wr(u.reg_read(SI), bytes(range(n)))
            return n
        if name == "memcpy" and self.observing and self.u32(self.table - 8):
            dest, src, n = map(u.reg_read, (DI, SI, DX))
            if src in self.sources:
                label = self.sources[src]
                check(label not in self.copies and self.blocks[dest] == (n, 1))
                self.mark("copy-" + label, self.rq(u.reg_read(SP)))
                self.copies[label] = dest
        return super().host(u, name)

    def borrow(self, u, access, a, size, v, _):
        check(size == 8 and (v & MUT) in (MUT, 0))
        self.mark("borrow" if (v & MUT) == MUT else "release", u.reg_read(IP))

    def capture(self, u, pc, size, key):
        if not self.observing:
            check(key == "publish")
            return
        self.mark(key, self.rq(u.reg_read(SP)))
        x, y = u.reg_read(DI), u.reg_read(SI)
        if key == "busy":
            f, n, line, col = unpack("<QQII", self.rd(x, 24))
            check(self.rd(f, n) == b"src/graphwar_function_manager.rs")
            if self.reference:
                check((line, col) == (161, 26))
            raise Stop("busy")
        if key == "oom":
            check((x, y) == (1, self.failed_size))
            raise Stop("oom")
        check(
            x == self.queue + 24 and self.rq(y) == HIGH + 35 and self.u32(y + 56) == SID
        )
        check(self.strings(y + 8) == self.expected)
        check(self.strings(self.row() + 24) == self.expected)
        check(self.rq(self.row() + 72) == self.absent)
        check(self.rd(self.row() + 96, 12) == pack("<3I", 1, 210, 0))
        for name, offset in [("raw", 16), ("correction", 40)]:
            if name in self.copies:
                check(self.rq(y + offset) == self.copies[name])
                check(self.rq(self.row() + offset + 16) != self.copies[name])

    def set(self, raw, corr, tick):
        self.sources = {}

        def arg(name, text):
            if text is None:
                return 0, 0
            p = self.alloc(max(1, len(text)))
            self.wr(p, text)
            self.sources[p] = name
            return p, len(text)

        self.wr(self.tick + 88, pack("<I", tick))
        self.invoke(
            self.pc["set"], self.fm, SID, *arg("raw", raw), *arg("correction", corr)
        )

    def case(self, raw, corr, staged, busy, fail):
        self.prepare()
        q = self.queue
        self.wr(q + 80, bytes([staged]))
        self.wr(q + 16, words(busy))
        self.expected = (raw, corr)
        self.fail, self.attempts, self.copies = fail, 0, {}
        self.events, self.sites = [], []
        h = self.uc.hook_add(UC_HOOK_MEM_WRITE, self.borrow, begin=q + 16, end=q + 16)
        self.uc.ctl_flush_tb()
        self.observing = True
        outcome = "ok"
        try:
            self.set(raw, corr, 210)
        except Stop as error:
            outcome = str(error)
        finally:
            self.observing = False
            self.uc.hook_del(h)
        check(outcome == ("busy" if busy else "oom" if fail else "ok"))
        check(not (self.old.keys() & self.blocks.keys()))
        p = self.row()
        check(self.strings(p + 24) == self.expected)
        check(
            self.rq(p + 72) == self.absent
            and self.rd(p + 96, 12) == pack("<3I", 1, 210, 0)
        )
        cap, ptr, count = unpack("<3Q", self.rd(p, 24))
        check(count <= cap < 128 and (not cap or self.blocks[ptr] == (cap * 16, 8)))
        tokens = [
            (self.rq(a), self.rq(a + 8) if self.rq(a) == 17 else 0)
            for a in range(ptr, ptr + 16 * count, 16)
        ]
        check(self.rq(q + 48) == 3 + int(outcome == "ok" and not staged))
        check(self.rq(q + 72) == int(outcome == "ok" and staged))
        check(self.strings(self.rq(q + 32) + 8) == (b"x", b"x+0.75"))
        if outcome == "ok":
            check(
                self.rq(q + 16) == self.u32(self.table - 8) == 0
                and self.rq(self.tick) == 1
            )
            addr = self.rq(q + 64) if staged else self.rq(q + 32) + 3 * 72
            check(self.strings(addr + 8) == self.expected)
        return outcome, tokens, self.events


def run(player, trace):
    guest = Records(player)
    rows = {}
    if trace:
        print({k: hex(v) for k, v in guest.pc.items()})
    for label, args in CASES.items():
        rows[label] = guest.case(*args)
        if trace:
            print(label, rows[label])
            print("sites", guest.sites)
    return rows


def expected_events(raw, corr, staged, busy, fail, *, previous=False):
    # Borrow writes are observed before they take effect. A shared borrow
    # (1) blocks the transition from 0 to an exclusive queue borrow (-1).
    events = [("drop-" + k, busy) for k in ("tokens", "raw", "correction", "points")]
    attempts, borrow = 0, busy
    for key in (
        ("borrow", "raw", "correction") if previous else ("correction", "borrow", "raw")
    ):
        if key == "borrow":
            events.append(("busy" if busy else "borrow", borrow))
            if busy:
                return events
            borrow = -1
            continue
        text = raw if key == "raw" else corr
        if text:
            attempts += 1
            events.append(("alloc-" + str(len(text)), borrow))
            if attempts == fail:
                return events + [("oom", borrow)]
            events.append(("copy-" + key, borrow))
    return events + [("publish", -1), ("release", -1)]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument(
        "--player", type=Path, help="Check the unstripped release against the original"
    )
    p.add_argument(
        "--previous", type=Path, help="Reproduce the pinned earlier release discrepancy"
    )
    p.add_argument("--trace", action="store_true")
    args = p.parse_args()
    if not (args.player or args.previous) or not __debug__:
        p.error("Use --player and/or --previous, with Python assertions enabled")
    original = run(None, args.trace)
    for key, case in CASES.items():
        check(
            original[key][2] == expected_events(*case),
            ("unexpected Linux ordering", key),
        )
    if args.previous:
        check(
            sha256(args.previous.read_bytes()).hexdigest() == PREVIOUS,
            "wrong previous image",
        )
        old = run(args.previous, args.trace)
        for key, case in CASES.items():
            check(old[key][:2] == original[key][:2], ("outcome or token mismatch", key))
            check(
                old[key][2] == expected_events(*case, previous=True),
                ("old ordering", key),
            )
        diff = [k for k in CASES if old[k] != original[k]]
        check(
            diff
            == [
                "replace",
                "buffered",
                "empty-raw",
                "busy",
                "fail-first",
                "fail-second",
            ],
            diff,
        )
        print(
            "Previous release differed in",
            len(diff),
            "of",
            len(CASES),
            "cases:",
            ", ".join(diff),
        )
    if args.player:
        current = run(args.player, args.trace)
        for key in CASES:
            check(
                current[key] == original[key],
                (key, "reference", original[key], "player", current[key]),
            )
        print(
            "Matched",
            len(CASES),
            "replacements including 2 borrow and 2 allocation failures",
        )


if __name__ == "__main__":
    main()
