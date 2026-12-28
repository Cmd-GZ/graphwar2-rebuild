#!/usr/bin/env python3
"""Run the soldier removal subscription and queue pump on supplied guest libraries.

The constructor installs real callbacks. A fixed seed and synthetic rows isolate
the event and borrow order. The Linux panic cases stop before formatting/unwind.
"""

import argparse
import struct
from pathlib import Path

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm64_const import UC_ARM64_REG_X0 as X0, UC_ARM64_REG_LR as LR
from unicorn.x86_const import UC_X86_REG_RBX as BX

from campaign_dispatch import calls, callsite
from legacy_manager_sites import legacy_manager, soldier_callback
from linux_oracle import REF_DIR, LinuxOracle, _require as check
from manager_callbacks import handler_inputs, seed_map
from player_machine import Machine, AX, DI, SI, DX, CX, R8, SP, IP

HI = 1 << 63
MUT = 2**64 - 1
REMOVED = HI + 14
ROWS = {7: 42, 9: 42, 8: 7, 10: 9, 42: 8, 11: 11, 17: 99}
NAME = "graphwar_soldier_manager::GraphwarSoldierManager"


def pack(*x):
    return struct.pack(f"<{len(x)}Q", *x)


def entry(ident, tag=REMOVED):
    return struct.pack("<QI", tag, ident).ljust(72, b"\0")


class Halt(Exception):
    pass


def player_end(m, start):
    return min(pc for pc, _ in m.symbols if pc > start)


def strong_load(body):
    """Find the one strong count load, zero test and conditional skip."""
    hits = []
    for load, test, branch in zip(body, body[1:], body[2:]):
        for reg in ("rsi", "rdx"):
            if (load[2:] == ("mov", f"{reg}, qword ptr [rbx]")
                    and test[2:] == ("test", f"{reg}, {reg}") and branch[2] == "je"):
                hits.append(load[0])
    check(len(hits) == 1, ("inline strong count", hits))
    return hits[0]


def inline_sites(m, once, mutable, retain):
    """Resolve the two direct calls and both inlined checks from the installed slots."""
    cs = Cs(CS_ARCH_X86, CS_MODE_64)

    def site(start, op, arg):
        code = cs.disasm_lite(m.rd(start, player_end(m, start) - start), start)
        hits = [pc for pc, _, ins, operands in code if (ins, operands) == (op, arg)]
        check(len(hits) == 1, ("inline callback", hex(start), op, arg, hits))
        return hits[0]

    shim = site(once, "call", hex(mutable))
    body = list(cs.disasm_lite(m.rd(mutable, player_end(m, mutable) - mutable), mutable))
    strong = strong_load(body)
    tag = site(mutable, "cmp", "rcx, rdx")
    call = site(mutable, "call", hex(retain))
    check(strong < tag < call, "upgrade, tag and retain order")
    return shim, strong, tag, call


class Run:
    def __init__(self, linux, m, platform):
        self.linux, self.m, self.platform = linux, m, platform
        self.x86_elf = platform in ("linux", "player")
        self.regs = (DI, SI, DX, CX, R8) if self.x86_elf else getattr(m, "args", range(X0, X0 + 5))
        self.trace, self.installed, self.panics = [], [], []
        self.body_calls = self.upgrades = self.handled = self.filtered = 0
        self.retain_call = None
        legacy = platform == "player" and legacy_manager(m, NAME)
        if platform == "linux":
            new, sub, self.pump, add = 0x455760, 0x3D38F0, 0x3D3630, 0x3D3530
            weak, self.method, retain = 0x3D1EE0, 0x4556D0, 0x444FD0
            borrow, tag, self.slow = m.rq(0x9BA6D0), m.rq(0x9BA608), m.rq(0x9BAEA0)
        elif platform == "android":
            new, sub, self.pump, add = 0x49D590, 0x486BC8, 0x486970, 0x3D7A40
            weak, self.method, retain = 0x3D5A78, 0x49D4D4, 0x468224
        else:
            if self.x86_elf:
                if legacy:

                    def one(name):
                        return m.pick(name.replace(">::", "::"))

                    self.method = one(NAME + ">::handle_entity_removed_event")
                    weak = None
                    retains = set(m.sites("hashbrown::map::HashMap<K,V,S,A>::retain"))
                    hits = [t for _, _, t in calls(m, self.method) if t in retains]
                    check(len(hits) <= 1, ("ambiguous soldier retain", hits))
                    retain = hits[0] if hits else None
                else:
                    one = m.pick
                    weak_name = (
                        "::call::<gw2_rebuild::"
                        + NAME
                        + ", &gw2_rebuild::graphwar_event::GraphwarEvent>"
                    )
                    method_name = NAME + ">::handle_entity_removed_event"
                    # The handler and its retain loop can be outlined independently.
                    retain_name = "::retain::<<gw2_rebuild::" + method_name + "::{closure#0}>"
                    if any(n.endswith((weak_name, method_name)) for _, n in m.symbols):
                        weak, self.method = one(weak_name), one(method_name)
                    else:
                        weak = self.method = None
                    retain = one(retain_name) if any(n.endswith(retain_name) for _, n in m.symbols) else None
                    check(self.method or retain, "missing soldier removal handler and retain")
                    self.slow = one(NAME + ">>>::drop_slow")
                if self.method and retain:
                    self.retain_call, after = callsite(m, self.method, retain)
                    check(after == self.retain_call + 5, "expected direct retain call")
                borrow, tag = (
                    one("core::cell::panic_already_borrowed"),
                    one("core::panicking::panic"),
                )
            else:

                def one(name):
                    [pc] = [
                        pc for sym, pcs in m.image.names.items() if sym.endswith(name) for pc in pcs
                    ]
                    return pc

                retain = m.image.one(
                    "<hashbrown::map::HashMap<u32, u32, std::hash::random::RandomState>>"
                    "::retain::<<graphwarrust::"
                    + NAME
                    + ">::handle_entity_removed_event::{closure#0}>"
                )
                weak = None
            new = one(NAME + ">::new")
            sub = one("::GraphwarEventHandler>::subscribe_to_event")
            self.pump = one("::GraphwarEventHandler>::process_events")
            add = one("::GraphwarEventQueue>::add_event")

        self.inline_owner = range(0)
        self.pending = None
        if platform == "player":
            owner = retain or self.method
            ends = [end for _, end, target in calls(m, owner) if target == add]
            check(len(ends) <= 1, ("ambiguous queue calls", ends))
            self.emit_return = ends[0] if ends else None
            if ends:
                check(owner < ends[0] < player_end(m, owner), "queue call outside handler")
            else:
                self.inline_owner = range(owner, player_end(m, owner))
        self.hooks = []

        def at(pc, fn):
            def observe(u, *_):
                fn(*map(u.reg_read, self.regs[:5]))

            self.hooks.append(m.uc.hook_add(UC_HOOK_CODE, observe, begin=pc, end=pc))

        def subscribe(h, label, n, env, table):
            rc = m.rq(env)
            check(h == self.handler)
            check(m.rd(rc, 24) == pack(1, len(self.installed) + 3, MUT), "constructor borrow")
            check(m.rd(table + 8, 16) == pack(8, 8), "capture layout")
            self.installed.append((m.rd(label, n), env, table))

        at(sub, subscribe)
        at(add, self.emit)
        if weak:
            at(weak, self.upgrade)
            at(self.method, self.handle)
        if retain:
            at(retain, self.retain)
        if self.x86_elf:
            at(borrow, lambda loc, *_: self.panic("borrow", loc))
            at(tag, lambda ptr, n, loc, *_: self.panic(m.rd(ptr, n).decode(), loc))
        self.handler, self.q, self.container = handler_inputs(m)
        self.rc = rc = m.invoke(new, self.handler, self.q, self.container)
        check(
            [k for k, _, _ in self.installed] == [b"new_connection_event", b"entity_removed_event"]
        )
        check(m.rd(rc, 48) == pack(1, 4, 0, rc, self.q, self.container))
        check(m.rq(self.handler + 32) == 2, "installed subscription count")
        check(all(m.rq(env) == rc for _, env, _ in self.installed))
        _, self.env, table = self.installed[1]
        self.once, self.mutable = m.rq(table + 24), m.rq(table + 32)
        if platform == "linux":
            check((table, self.once, self.mutable) == (0x9569A8, 0x45DE10, 0x455720))
        if legacy:
            weak, self.slow = soldier_callback(m, self.mutable, self.method, new)
            at(weak, self.upgrade)
            at(self.method, self.handle)
        self.inline = platform == "player" and weak is None
        if self.inline:
            inline = inline_sites(m, self.once, self.mutable, retain)
            self.shim, strong, compare, self.retain_call = inline
            at(strong, self.inline_upgrade)
            at(compare, self.inline_handle)
        at(self.once, lambda *args: self.callback(True, *args))
        at(self.mutable, lambda *args: self.callback(False, *args))
        self.watch = {
            rc: "strong",
            rc + 8: "weak",
            rc + 16: "manager",
            self.q + 16: "queue",
            rc + 72: "rows",
        }
        for p in self.watch:
            self.hooks.append(m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=p, end=p))
        m.uc.ctl_flush_tb()
        self.sites = table, self.once, self.mutable, weak, getattr(self, "method", None), retain
        if self.inline:
            self.sites += inline

    def close(self):
        for hook in self.hooks:
            self.m.uc.hook_del(hook)
        self.m.uc.ctl_flush_tb()

    def write(self, u, op, p, width, value, _):
        check(width == 8)
        if p == self.q + 16 and u.reg_read(IP) in self.inline_owner:
            self.inline_push(value & MUT)
        self.trace.append((self.watch[p], value))

    def inline_push(self, value):
        # Observe the actual FIFO or staging slot before the queue guard drops.
        m, q = self.m, self.q
        cap, base, head, count, limit, buf, n = struct.unpack("<7Q", m.rd(q + 24, 56))
        staged = m.rd(q + 80, 1)[0]
        if value == MUT:
            check(self.pending is None and m.rq(q + 16) == 0 and staged in (0, 1))
            check(head < cap and count < cap and n < limit)
            slot = buf + 72 * n if staged else base + 72 * ((head + count) % cap)
            self.pending = slot, (cap, base, head, count + 1 - staged, limit, buf, n + staged, staged)
        else:
            check(value == 0 and self.pending is not None)
            slot, expected = self.pending
            check((cap, base, head, count, limit, buf, n, staged) == expected)
            self.record_emit(slot)
            self.pending = None

    def callback(self, once, env, event, *_):
        check(self.m.rq(env) == self.rc)
        if not once:
            self.body_calls += 1
        # Some consuming shims re-enter the mutable body with a stack copy.
        if env != self.env:
            check(self.inline or self.platform.startswith("mac"))
            check(not once and self.event == event)
            sp = self.m.uc.reg_read(SP if self.inline else self.m.sp)
            check(sp <= env < sp + 128)
            if self.inline:
                check(self.m.rq(sp) == self.shim + 5, "consuming shim caller")
                return
            site = self.m.uc.reg_read(LR) - 4 if self.m.arm else self.m.rq(sp) - 5
            check(site == (0x31598 if self.m.arm else 0x7B991), hex(site))
            return
        self.event = event
        self.trace.append(("callback", self.m.rq(event + 8) & 0xFFFFFFFF))

    def inline_upgrade(self, _, event, *_args):
        # RSI still holds &event just before either form of the count load.
        check((self.m.uc.reg_read(BX), event) == (self.rc, self.event), "inline WeakCaller arguments")
        check(self.m.rq(self.rc + 8) == self.initial_weak + 1)
        self.upgrades += 1

    def inline_handle(self, _di, _si, expected, tag, _r8):
        m = self.m
        check(m.uc.reg_read(BX) == self.rc and m.rd(self.rc, 24) == pack(2, 5, MUT), "handler borrow")
        check((tag, expected) == (m.rq(self.event), REMOVED), "inline event tag")
        check(m.uc.reg_read(AX) == m.u32(self.event + 8), "inline event ID")
        self.handled += 1

    def upgrade(self, rc, fn, event, *_):
        check((rc, fn, event) == (self.rc, self.method, self.event), "WeakCaller arguments")
        check(self.m.rq(rc + 8) == self.initial_weak + 1)
        self.upgrades += 1

    def handle(self, obj, event, *_):
        check((obj, event) == (self.rc + 24, self.event), "handler arguments")
        check(self.m.rd(self.rc, 24) == pack(2, 5, MUT), "handler borrow")
        self.handled += 1

    def retain(self, table, key, sender, *_):
        m = self.m
        check((table, sender, m.rq(sender)) == (self.rc + 48, self.rc + 32, self.q))
        check(key != self.event + 8 and m.rd(key, 4) == m.rd(self.event + 8, 4), "copied entity ID")
        check(m.rd(self.rc, 24) == pack(2, 5, MUT))
        arm = self.platform in ("android", "mac-arm64")
        site = m.uc.reg_read(LR) - 4 if arm else m.rq(m.uc.reg_read(SP)) - 5
        check(
            site
            == {
                "linux": 0x4556F4,
                "android": 0x49D50C,
                "mac-x86_64": 0x7A707,
                "mac-arm64": 0x30188,
                "player": self.retain_call,
            }[self.platform],
            hex(site),
        )
        self.filtered += 1

    def rows(self):
        return tuple(
            struct.unpack("<II", self.m.rd(p, 8))
            for p in LinuxOracle.buckets(self.m, self.rc + 48, 8)
        )

    def emit(self, q, event, *_):
        m = self.m
        check(q == self.q + 24)
        if self.platform == "player":
            resume = m.rq(m.uc.reg_read(SP))
            check(resume == self.emit_return, ("expected retain caller", hex(resume), self.emit_return))
        self.record_emit(event)

    def record_emit(self, event):
        m = self.m
        check(m.rq(event) == REMOVED)
        check(m.rd(self.rc, 24) == pack(2, 5, MUT))
        check(m.rd(self.q, 24) == pack(2, 1, MUT))
        soldier = struct.unpack("<I", m.rd(event + 8, 4))[0]
        check(
            (soldier, struct.unpack("<I", m.rd(self.event + 8, 4))[0]) in self.rows(),
            "erase before emit",
        )
        self.trace.append(("emit", soldier, self.rows()))

    def panic(self, why, loc):
        m = self.m
        file = m.rd(m.rq(loc), m.rq(loc + 8)).decode()
        pc = m.rq(m.uc.reg_read(SP)) - 6
        check(m.rd(pc, 2) == b"\xff\x15", "expected call through GOT")
        self.panics.append((why, file, m.u32(loc + 16), m.u32(loc + 20), hex(pc)))
        raise Halt(why, file)

    def case(self, name, busy=0):
        m, rc, q = self.m, self.rc, self.q
        self.initial_weak = 4
        staged = int(name == "staged")
        direct = name not in ("pump", "staged")
        m.wr(
            q + 16,
            pack(
                busy if name in ("queue", "key") else 0,
                16,
                m.alloc(16 * 72),
                15,
                0 if direct else 3,
                16,
                m.alloc(16 * 72),
                0,
                staged,
            ),
        )
        if name == "manager":
            m.wr(rc + 16, pack(busy))
        seed_map(self.linux, m, rc + 48, 8, {s: struct.pack("<II", s, p) for s, p in ROWS.items()})
        event = m.alloc(72)
        m.wr(event, entry(10 if name == "key" else 42, HI + 5 if name == "tag" else REMOVED))
        for i, ident in enumerate([42, 11, 42]):
            m.wr(m.rq(q + 32) + ((15 + i) % 16) * 72, entry(ident))
        failure = None
        try:
            if direct:
                m.invoke(self.once if name == "once" else self.mutable, self.env, event)
            else:
                m.invoke(self.pump, self.handler)
        except Halt as exc:
            failure = exc.args
        check(self.pending is None, "unfinished inline push")
        calls = [x[1] for x in self.trace if x[0] == "callback"]
        emits = [x[1] for x in self.trace if x[0] == "emit"]
        expected = {
            "pump": ([42, 11, 42, 7, 9, 11, 8, 10], [7, 9, 11, 8, 10]),
            "staged": ([42, 11, 42], [7, 9, 11]),
            "once": ([42], [7, 9]),
        }
        check(
            (calls, emits) == expected.get(name, ([10 if name == "key" else 42], [])),
            (name, calls, emits),
        )
        if self.x86_elf or self.platform == "android":
            check(self.upgrades == len(calls))
            check(self.handled == len(calls) - int(name == "manager"))
            check(self.body_calls == len(calls) - int(name == "once" and not self.inline))
        else:
            check(self.body_calls == len(calls))
        if self.platform != "player" or self.retain_call is not None:
            check(self.filtered == len(calls) - int(name in ("manager", "tag")))
        wanted = {
            "manager": ("borrow", "src/weak_caller.rs"),
            "queue": ("borrow", "src/graphwar_soldier_manager.rs"),
            "tag": ("explicit panic", "src/graphwar_soldier_manager.rs"),
        }.get(name)
        check(failure == wanted, (failure, wanted))
        deleted = {
            "pump": {42, 7, 9, 11, 8, 10},
            "staged": {42, 7, 9, 11},
            "once": {42, 7, 9},
            "queue": {42},
            "key": {10},
        }.get(name, set())
        check(
            dict(self.rows()) == {s: p for s, p in ROWS.items() if s not in deleted},
            (name, self.rows()),
        )
        if not failure:
            check(m.rd(rc, 24) == pack(1, 4 - int(name == "once"), 0))
            check(m.rq(q + 16) == (busy if name == "key" else 0))
        check(m.rq(q + 48) == (2 if name == "once" else 0) and m.rq(q + 72) == 3 * staged)
        if staged or name == "once":
            data = m.rq(q + 64 if staged else q + 32)
            for i, value in enumerate(emits):
                check(m.rd(data + 72 * (i if staged else (i + 15) % 16), 12) == entry(value)[:12])
        return self.trace, self.rows(), m.rd(rc, 24), m.rd(q + 16, 8), m.rq(q + 40)

    def expired(self):
        m, rc = self.m, self.rc
        self.initial_weak = 2
        # Start from the original constructor's empty map, after the final strong decrement.
        m.wr(rc, pack(0))
        box = m.alloc(8)
        m.wr(box, pack(rc))
        m.invoke(self.slow, box)
        check(m.rd(rc, 24) == pack(0, 2, 0) and m.rq(self.q) == m.rq(self.container + 8) == 1)
        event = m.alloc(72)
        m.wr(event, entry(42, HI + 5))
        m.invoke(self.mutable, self.env, event)
        check(m.rd(rc, 24) == pack(0, 2, 0))
        _, env, table = self.installed[0]
        m.invoke(m.rq(table), env)
        self.initial_weak = 1
        m.invoke(self.once, self.env, event)
        check(
            self.upgrades == 2
            and self.body_calls == 1 + int(self.inline)
            and not self.handled
            and not self.filtered
            and m.frees.count(rc) == 1
            and rc not in m.blocks
        )
        return self.trace


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, required=True)
    ap.add_argument("--cross", action="store_true", help="include Android and macOS 2.0.60")
    args = ap.parse_args()
    linux = Machine(REF_DIR / "game/libgraphwarrust.so", reference=True)
    cases = [("pump", 0), ("staged", 0), ("key", 1), ("key", MUT), ("once", 0)]
    invalid = [("manager", 1), ("manager", MUT), ("queue", 1), ("queue", MUT), ("tag", 0)]
    original = {}

    def run(vm, platform):
        matrix = cases + invalid + [("expired", 0)] if platform in ("linux", "player") else cases
        sites, panics = set(), set()
        for key in matrix:
            # A consumed closure or a failed borrow ends that manager's experiment.
            probe = Run(linux, vm, platform)
            try:
                result = probe.expired() if key[0] == "expired" else probe.case(*key)
                sites.add(probe.sites)
                panics.update(probe.panics)
                if platform == "linux":
                    original[key] = result
                else:
                    check(result == original[key], (platform, key, result, original[key]))
            finally:
                probe.close()
        [pcs] = sites
        if platform == "linux":
            check(
                panics
                == {
                    ("borrow", "src/weak_caller.rs", 17, 28, "0x3d1f6e"),
                    ("borrow", "src/graphwar_soldier_manager.rs", 99, 42, "0x4451ad"),
                    ("explicit panic", "src/graphwar_soldier_manager.rs", 105, 18, "0x45570e"),
                },
                panics,
            )
        print(platform, "table/once/mut/weak/method/retain", *(hex(x) if x else "-" for x in pcs[:6]))
        if pcs[6:]:
            print(platform, "inline shim/strong/tag/retain call", *map(hex, pcs[6:]))
        print(platform, len(matrix), "cases", *sorted(panics))

    run(linux, "linux")
    run(Machine(args.player), "player")
    if args.cross:
        from macos_machine import MachMachine, mac_imports
        from macos_symbols import images
        from manager_constructor_oracle import ArmClient

        run(ArmClient(), "android")
        for arch, image in images().items():
            vm = MachMachine(image, lse=True)
            mac_imports(vm, random_bytes=pack(11, 22))
            run(vm, "mac-" + arch)


if __name__ == "__main__":
    main()
